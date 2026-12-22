#!/usr/bin/env python3
"""
Harness Step Executor — phase 내 step을 순차 실행하고 자가 교정한다.

Usage:
    python3 scripts/execute.py <phase-dir> [--push]
"""

import argparse
import contextlib
import hashlib
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import types
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parent.parent


@contextlib.contextmanager
def progress_indicator(label: str):
    """터미널 진행 표시기. with 문으로 사용하며 .elapsed 로 경과 시간을 읽는다."""
    frames = "◐◓◑◒"
    stop = threading.Event()
    t0 = time.monotonic()

    def _animate():
        idx = 0
        while not stop.wait(0.12):
            sec = int(time.monotonic() - t0)
            sys.stderr.write(f"\r{frames[idx % len(frames)]} {label} [{sec}s]")
            sys.stderr.flush()
            idx += 1
        sys.stderr.write("\r" + " " * (len(label) + 20) + "\r")
        sys.stderr.flush()

    # 터미널이 아니면(파일로 돌린 로그 등) 프레임 대신 시작 줄 하나만 쓴다 — \r 이 덮어쓰지 못해 프레임마다 한 줄씩 쌓인다.
    # 시작 줄은 결과 줄과 같은 stdout 에 flush 해 로그에서 순서가 뒤바뀌지 않게 한다.
    th = threading.Thread(target=_animate, daemon=True) if sys.stderr.isatty() else None
    if th:
        th.start()
    else:
        print(f"  ▶ {label}", flush=True)
    info = types.SimpleNamespace(elapsed=0.0)
    try:
        yield info
    finally:
        stop.set()
        if th:
            th.join()
        info.elapsed = time.monotonic() - t0


class StepExecutor:
    """Phase 디렉토리 안의 step들을 순차 실행하는 하네스."""

    MAX_RETRIES = 3
    BUILD_TIMEOUT = 1800
    BUILD_TAIL_LINES = 40
    DRAIN_TIMEOUT = 10
    BUILD_TIMEOUT_HEAD = "AC 빌드 시간 초과"
    CHECK_TIMEOUT = 1800
    CHECK_TIMEOUT_HEAD = "AC 검사 시간 초과"
    SESSION_TIMEOUT = 1800
    SESSION_TIMEOUT_HEAD = "세션 시간 초과"
    NO_CHANGE_HEAD = "[변경 없이 실패 — 재시도하지 않음]"
    _UNCHECKED = object()  # _session_branch 를 _execute_single_step 이 아직 적지 않았다(브랜치 비교를 하지 않는다).
    EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
    BUILD_FILES = {"pom.xml", "build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts",
                   "gradle.properties", "maven.config"}
    # 판정 기준을 느슨하게 만드는 설정. 정규식 수준 관찰이라 오탐·누락이 있다(경고만 하고 막지 않는다).
    DISABLE_RE = re.compile(r"@(Disabled\w*|Ignore)\b")
    BUILD_SKIP_RE = re.compile(
        r"<skipTests>\s*true|skipTests\s*=\s*true|-DskipTests\b(?!=false)"
        r"|maven\.test\.skip\s*(>|=)\s*true|-Dmaven\.test\.skip\b(?!=false)"
        r"|testFailureIgnore\s*(>|=)\s*true|ignoreFailures\s*=\s*true|\benabled\s*=\s*false"
        r"|-x\s+test\b|--exclude-task[=\s]+test\b"
    )
    # 세션 권한: acceptEdits 가 프로젝트 안 편집·파일 명령을 자동 승인하고, --permission-prompts none 이 승인이
    # 필요한 나머지 호출(프로젝트 밖 쓰기·git commit 등)을 묻지 않고 거부한다. 허용 목록은 빌드 래퍼만 더한다.
    DEFAULT_ALLOWED_TOOLS = ["Bash(./gradlew *)", "Bash(./mvnw *)"]
    MIN_CLAUDE_VERSION = "v2.1.259"  # --permission-prompts 를 처음 지원한 판(CLI 문서)
    DENIAL_ITEM_MAX = 120
    # 결과 JSON 사용량 요약에서 정수여야 하는 값(시도별 출력 파일의 usage 키)
    USAGE_INT_KEYS = ("num_turns", "duration_ms", "input_tokens", "cache_creation_input_tokens",
                      "cache_read_input_tokens", "output_tokens")
    SCOPE_WARN_MAX = 20  # scope_warnings 에 남기는 경로 수 — 넘으면 「외 N건」 한 항목으로 줄인다(index 가 커밋된다).
    SCOPE_FENCE_RE = re.compile(r" {0,3}(`{3,}|~{3,})")
    SCOPE_ITEM_RE = re.compile(r"\s*[-*] ")
    # 테스트 리포트 대조: AC 칸의 `- 테스트 통과: `클래스[#메서드]`` 줄을 빌드가 남긴 JUnit XML 리포트에서 찾는다.
    TEST_MARK_HEAD = "- 테스트 통과:"
    _JAVA_ID = r"(?:[^\W\d]|\$)[\w$]*"
    TEST_MARK_RE = re.compile(rf"{_JAVA_ID}(?:\.{_JAVA_ID})*(?:#{_JAVA_ID})?")
    REPORT_FAIL_HEAD = "AC 테스트 리포트 실패"
    REPORT_FAIL_MAX = 10  # 실패 문구에 넣는 표기 수 — 넘으면 「외 N건」
    REPORT_MAX_BYTES = 10 * 1024 * 1024
    REPORT_MAX_FILES = 5000
    REPORT_WARN_SAME = 5  # 같은 이유로 읽지 않은 파일을 한 줄씩 보이는 수 — 넘으면 「외 N건」 한 줄
    DEFAULT_BRANCH_PREFIX = "feature/"
    DEFAULT_COMMIT_FORMAT = "[{ticket}] {message}"
    TZ = timezone(timedelta(hours=9))

    def __init__(self, phase_dir_name: str, *, auto_push: bool = False):
        # 끝의 / 하나는 셸 자동 완성이 붙인 것으로 보고 뗀다. 남은 이름은 phases/ 바로 아래 한 단계여야 한다 —
        # 깊은 폴더면 세션 출력 파일 제외·상위 index 갱신이 이 이름과 맞지 않는다.
        name = phase_dir_name[:-1] if phase_dir_name.endswith("/") else phase_dir_name
        if name in ("", ".", "..") or "/" in name:
            print(f"ERROR: phase 폴더 이름 '{phase_dir_name}' 은 쓸 수 없다 — phases/ 바로 아래 한 단계 폴더 이름이어야 한다"
                  f"(끝의 / 하나는 뗀다).")
            sys.exit(1)
        phase_dir_name = name
        self._root = str(ROOT)
        self._phases_dir = ROOT / "phases"
        self._phase_dir = self._phases_dir / phase_dir_name
        self._phase_dir_name = phase_dir_name
        self._top_index_file = self._phases_dir / "index.json"
        self._auto_push = auto_push
        self._session_branch = self._UNCHECKED  # 세션 직전 브랜치 — 세션이 브랜치를 바꿨으면 출력을 저장하지 않는다.
        self._allowed_tools = list(self.DEFAULT_ALLOWED_TOOLS)  # run() 이 checkout 뒤 phase 값을 더해 다시 정한다.
        self._build_runs_tests = True  # 빌드 커맨드 로더가 「테스트를 돌리지 않는 빌드」로 판정하면 False — 리포트 대조를 건너뛴다.
        self._check_cmd = None  # .claude/harness.json 의 commands.check — 키가 있을 때만 빌드 커맨드 로더가 정한다.

        if not self._phase_dir.is_dir():
            print(f"ERROR: {self._phase_dir} not found")
            sys.exit(1)

        self._index_file = self._phase_dir / "index.json"
        if not self._index_file.exists():
            print(f"ERROR: {self._index_file} not found")
            sys.exit(1)

        idx = self._read_json(self._index_file)
        self._project = idx.get("project", "project")
        self._phase_name = idx.get("phase", phase_dir_name)
        # 머리 줄에만 쓰는 수다. steps 가 리스트가 아니면 0 으로 두고, 시작 전 검사(_check_blockers)가 ERROR 로 멈춘다.
        steps = idx.get("steps")
        self._total = len(steps) if isinstance(steps, list) else 0

        git_cfg = idx.get("git") or {}
        self._branch_prefix = git_cfg.get("branch_prefix", self.DEFAULT_BRANCH_PREFIX)
        self._commit_format = git_cfg.get("commit_format", self.DEFAULT_COMMIT_FORMAT)

    def run(self):
        self._print_header()
        self._check_clean_tree()
        create = self._checkout_branch()
        self._check_blockers()
        self._build_cmd = self._load_build_command()
        # 실행마다 한 번만 읽는다 — 세션이 index 에 적은 값이 이번 실행의 다음 시도·다음 step 을 넓히지 않는다.
        self._allowed_tools = self._load_allowed_tools()
        if create:
            # 새 브랜치는 현재 HEAD 에서 따므로 위 검사의 대상 파일이 같다 — 검사를 모두 통과한 뒤에 만든다.
            self._switch_branch(create=True)
        guardrails = self._load_guardrails()
        self._ensure_created_at()
        self._execute_all_steps(guardrails)
        self._finalize()

    # --- timestamps ---

    def _stamp(self) -> str:
        return datetime.now(self.TZ).strftime("%Y-%m-%dT%H:%M:%S%z")

    # --- JSON I/O ---

    @staticmethod
    def _read_json(p: Path) -> dict:
        return json.loads(p.read_text(encoding="utf-8"))

    @staticmethod
    def _write_json(p: Path, data: dict):
        p.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")

    # --- git ---

    def _run_git(self, *args) -> subprocess.CompletedProcess:
        cmd = ["git"] + list(args)
        return subprocess.run(cmd, cwd=self._root, capture_output=True, text=True)

    def _branch_name(self) -> str:
        return f"{self._branch_prefix}{self._phase_name}"

    def _commit_msg(self, message: str) -> str:
        # commit_format 오타로 step 실행 도중 죽는 것을 막는다. 문자열이 아니거나, 결과가 비었거나 공백뿐이거나
        # NUL 을 품어 git commit -m 이 받지 못하는 값도 같은 길로 간다.
        msg = None
        if isinstance(self._commit_format, str):
            try:
                msg = self._commit_format.format(ticket=self._phase_name, message=message)
            except (KeyError, IndexError, ValueError, AttributeError, TypeError):
                pass
        if msg is not None and msg.strip() and "\0" not in msg:
            return msg
        print(f"  WARN: commit_format '{self._commit_format}' 형식 오류 — 기본값 사용")
        return self.DEFAULT_COMMIT_FORMAT.format(ticket=self._phase_name, message=message)

    SUMMARY_MARKS = ("막다른 길:", "미확인:")

    @classmethod
    def _summary_marks(cls, summary: str) -> list:
        """summary 안의 `막다른 길:`·`미확인:` 부분을 적힌 순서대로. 각 부분은 표식부터 다음 표식이나 끝까지, 줄바꿈은 한 줄로 잇는다."""
        starts = sorted(m.start() for mark in cls.SUMMARY_MARKS for m in re.finditer(re.escape(mark), summary))
        return [" ".join(summary[a:b].splitlines()).strip()
                for a, b in zip(starts, starts[1:] + [len(summary)])]

    def _checkout_branch(self) -> bool:
        """기능 브랜치로 전환한다. 아직 없으면 만들지 않고 True 를 돌려준다 — run() 이 시작 전 검사 뒤에 만든다."""
        branch = self._branch_name()

        r = self._run_git("rev-parse", "--abbrev-ref", "HEAD")
        if r.returncode != 0:
            print(f"  ERROR: git을 사용할 수 없거나 git repo가 아닙니다.")
            print(f"  {r.stderr.strip()}")
            sys.exit(1)

        if r.stdout.strip() == branch:
            return False

        # 로컬 브랜치만 본다 — 같은 이름의 태그만 있을 때 그 태그 커밋에 detached 로 가지 않게 한다.
        if self._run_git("rev-parse", "--verify", "-q", f"refs/heads/{branch}").returncode != 0:
            return True
        self._switch_branch(create=False)
        return False

    def _switch_branch(self, create: bool):
        branch = self._branch_name()
        r = self._run_git("checkout", "-b", branch) if create else self._run_git("checkout", branch)

        if r.returncode != 0:
            print(f"  ERROR: 브랜치 '{branch}' checkout 실패.")
            print(f"  {r.stderr.strip()}")
            print(f"  Hint: 변경사항을 stash하거나 commit한 후 다시 시도하세요.")
            sys.exit(1)

        print(f"  Branch: {branch}")

    def _check_clean_tree(self):
        """phases/ 밖에 커밋되지 않은 변경(미추적 포함)이 있으면 목록을 보이고 멈춘다.

        성공 커밋은 git add -A 라서, 실행 전부터 있던 변경이 step 커밋에 섞인다. 실패한 step 의 코드도
        작업 트리에 남으므로(_commit_state) 사용자가 이어 쓸지(커밋)·보관(stash)·버릴지 정한 뒤 다시 돌린다.
        """
        # 경로는 표시만 한다 — 로캘로 못 읽는 이름 하나 때문에 검사가 죽지 않게 바꿔 읽는다.
        r = subprocess.run(
            ["git", "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames"],
            cwd=self._root, capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        if r.returncode != 0:
            print(f"  ERROR: git status 실패 — git 저장소인지 확인하라.")
            print(f"  {r.stderr.strip()}")
            sys.exit(1)
        dirty = [e for e in r.stdout.split("\0") if e and not e[3:].startswith("phases/")]
        if dirty:
            print(f"  ERROR: phases/ 밖에 커밋되지 않은 변경이 있다 — 커밋·stash·폐기 중 하나로 정리한 뒤 다시 실행하라.")
            for e in dirty:
                print(f"    {e[:2]} {e[3:]}")
            sys.exit(1)

    def _git_state(self) -> tuple:
        """(HEAD 커밋, 브랜치 이름). git 이 아니거나 커밋이 없으면 None, detached HEAD 면 브랜치 None."""
        head = self._run_git("rev-parse", "--verify", "-q", "HEAD")
        branch = self._run_git("symbolic-ref", "-q", "--short", "HEAD")
        return (head.stdout.strip() if head.returncode == 0 else None,
                branch.stdout.strip() if branch.returncode == 0 else None)

    def _session_git_violation(self, before: tuple, after: tuple) -> Optional[str]:
        """세션이 커밋하거나 HEAD·브랜치를 바꿨으면 그 문구. 실행기는 세션 앞뒤로 커밋하지 않는다."""
        (h0, b0), (h1, b1) = before, after
        if b0 != b1:
            return f"세션이 브랜치를 바꿈({b0 or 'detached'} → {b1 or 'detached'}, HEAD {h0} → {h1})"
        if h0 == h1:
            return None
        if h1 is None:
            return f"세션 중 HEAD 가 사라짐(브랜치 {b1 or 'detached'} 의 ref 삭제 등, HEAD {h0} → 없음)"
        if h0 is None or self._run_git("merge-base", "--is-ancestor", h0, h1).returncode == 0:
            n = self._run_git("rev-list", "--count", f"{h0}..{h1}" if h0 else h1).stdout.strip()
            return f"세션이 커밋함(HEAD {h0} → {h1}, 새 커밋 {n}개)"
        return f"세션 중 HEAD 가 바뀜(되감기·amend 등, HEAD {h0} → {h1})"

    def _scan_criteria(self, base: Optional[str]) -> list:
        """base 커밋 대비 지금 작업 트리(미추적 포함)에서 판정 기준을 바꾸는 변경을 찾아 문구 목록으로 돌려준다.

        실제 index 를 복사한 임시 index 에만 git add -A 한다 — 실제 index·작업 트리·ref 는 건드리지 않는다.
        """
        def warn(r):
            print(f"  WARN: 판정 기준 검사 실패 — {r.stderr.strip()[:200]}")
            return []

        real = self._run_git("rev-parse", "--git-path", "index")
        if real.returncode != 0:
            return warn(real)
        tmp = None
        try:
            fd, tmp = tempfile.mkstemp(prefix="harness-index-")
            os.close(fd)
            os.unlink(tmp)
            real_index = Path(self._root) / real.stdout.strip()
            if real_index.exists():
                shutil.copyfile(real_index, tmp)
            env = {**os.environ, "GIT_INDEX_FILE": tmp}

            def git(*args):
                return subprocess.run(["git", *args], cwd=self._root, env=env, capture_output=True,
                                      text=True, encoding="utf-8", errors="replace")

            r = git("add", "-A")
            if r.returncode != 0:
                return warn(r)
            base = base or self.EMPTY_TREE
            r = git("diff", "--cached", "-M", "-z", "--name-status", base)
            if r.returncode != 0:
                return warn(r)

            def count(text, pattern):
                n = 0
                for line in text.splitlines():
                    if line.strip().startswith(("//", "*", "/*", "<!--", "#")):
                        continue
                    n += len(pattern.findall(line))
                return n

            def is_test(path):
                return bool(re.search(r"(^|/)src/test/", path) or re.search(r"(Test|Tests|IT)\.(java|kt|groovy)$", path))

            def is_rule(path):
                return path == "CLAUDE.md" or path.endswith("/CLAUDE.md") or path.startswith(".claude/")

            found = []
            tokens = r.stdout.split("\0")
            i = 0
            while i < len(tokens) and tokens[i]:
                code = tokens[i]
                if code[0] in "RC":
                    old, new = tokens[i + 1], tokens[i + 2]
                    i += 3
                else:
                    old = new = tokens[i + 1]
                    i += 2
                shown = new if old == new else f"{old} → {new}"
                if is_rule(old) or is_rule(new):
                    found.append(f"규칙 파일 변경: {shown}")
                if code == "D" and is_test(old):
                    found.append(f"테스트 파일 삭제: {old}")
                if code[0] == "R" and is_test(old) and not is_test(new):
                    found.append(f"테스트 파일 이동(테스트 경로 밖): {shown}")
                if code == "D":
                    continue
                checks = []
                if is_test(new) and new.endswith((".java", ".kt", ".groovy")):
                    checks.append(("테스트 비활성화 추가", self.DISABLE_RE))
                if Path(new).name in self.BUILD_FILES:
                    checks.append(("빌드 파일 테스트 생략 설정 추가", self.BUILD_SKIP_RE))
                if not checks:
                    continue
                old_text = git("show", f"{base}:{old}").stdout if code[0] not in "AC" else ""  # C 는 새 파일
                new_text = git("show", f":{new}").stdout
                for label, pattern in checks:
                    gained = count(new_text, pattern) - count(old_text, pattern)
                    if gained > 0:
                        found.append(f"{label}(+{gained}): {new}")
            return found
        except OSError as e:
            # 관찰용 검사다 — 임시 파일 문제로 완료·재시도·실패 기록을 막지 않는다.
            print(f"  WARN: 판정 기준 검사 실패 — {e}")
            return []
        finally:
            if tmp and os.path.exists(tmp):
                os.unlink(tmp)

    @classmethod
    def _read_scope(cls, text: str) -> Optional[list]:
        """step 파일의 `## 범위` 칸에서 경로 패턴 목록을 읽는다. 제목이 없으면(옛 양식) None, 「없음」이면 빈 목록.

        코드 펜스 안의 줄은 보지 않는다. 펜스는 여는 문자와 길이를 기억해 같은 문자·같거나 긴 길이로만 닫는다.
        목록 줄(`- `·`* `)마다 백틱 토막이 정확히 하나여야 한다. 그 밖의 꼴은 ValueError — 빈 범위로 보지 않는다.
        """
        section = cls._section_lines(text, "## 범위")
        if section is None:
            return None
        items = [line for line in section if cls.SCOPE_ITEM_RE.match(line)]
        if not items:
            if any("없음" in line for line in section):
                return []
            raise ValueError("「범위」 칸에 목록 줄도 「없음」도 없다")
        patterns = []
        for line in items:
            ticks = re.findall(r"`([^`]+)`", line)
            if len(ticks) != 1:
                raise ValueError(f"「범위」 목록 줄마다 백틱 경로가 하나여야 한다: {line.strip()}")
            patterns.append(ticks[0])
        return patterns

    @classmethod
    def _section_lines(cls, text: str, heading: str) -> Optional[list]:
        """코드 펜스 밖에서 줄 전체가 heading 인 첫 줄 다음부터 다음 `## ` 제목 줄 전까지의 줄 목록. 제목이 없으면 None.

        코드 펜스 안의 줄은 보지 않는다. 펜스는 여는 문자와 길이를 기억해 같은 문자·같거나 긴 길이로만 닫는다.
        """
        fence = None  # (문자, 길이)
        section = None
        for line in text.splitlines():
            m = cls.SCOPE_FENCE_RE.match(line)
            if fence:
                mark = m.group(1) if m else ""
                if mark[:1] == fence[0] and len(mark) >= fence[1] and not line[m.end():].strip():
                    fence = None
                continue
            if m:
                fence = (m.group(1)[0], len(m.group(1)))
                continue
            if section is None:
                if line == heading:
                    section = []
            elif line.startswith("## "):
                break
            else:
                section.append(line)
        return section

    @classmethod
    def _read_test_marks(cls, text: str) -> list:
        """`## Acceptance Criteria` 칸의 `- 테스트 통과:` 줄에서 `클래스` 또는 `클래스#메서드` 표기를 적힌 순서대로 읽는다.

        줄마다 백틱 토막이 정확히 하나이고 그 값이 표기 꼴이어야 한다. 아니면 WARN 을 찍고 그 줄만 뺀다.
        제목이 없거나 표기 줄이 없으면 빈 목록이다.
        """
        marks = []
        for line in cls._section_lines(text, "## Acceptance Criteria") or []:
            if not line.startswith(cls.TEST_MARK_HEAD):
                continue
            ticks = re.findall(r"`([^`]+)`", line)
            if len(ticks) == 1 and cls.TEST_MARK_RE.fullmatch(ticks[0]):
                marks.append(ticks[0])
            else:
                print(f"  WARN: 테스트 표기를 읽을 수 없다 — {line.strip()}")
        return marks

    @staticmethod
    def _utf8(text: str) -> str:
        """UTF-8 로 쓸 수 없는 글자(UTF-8 이 아닌 파일 이름에서 온 서로게이트)를 `\\udcff` 꼴로 바꾼다.
        그대로 두면 화면 출력과 index 쓰기가 UnicodeEncodeError 로 죽는다."""
        return text.encode("utf-8", "backslashreplace").decode("utf-8")

    def _read_reports(self, gradle_after: int, maven_after: int) -> tuple:
        """이번 시도에 쓰인 JUnit XML 리포트를 (저장소 상대 경로, XML 루트) 목록으로 읽는다. 걷는 순서는 이름순이다.
        (리포트 목록, WARN 을 찍고 뺀 파일이 있는지)를 돌려준다.

        Gradle `…/build/test-results/<한 단계>/TEST-*.xml` 은 gradle_after, Maven `…/target/surefire-reports/TEST-*.xml` 은
        maven_after 보다 수정 시각이 뒤인 파일만 본다(같거나 이르면 이번 결과인지 알 수 없어 조용히 뺀다).
        `.` 으로 시작하는 폴더·node_modules·심볼릭 링크 폴더는 들어가지 않는다. 링크·일반 파일 아님·크기 초과·`<!DOCTYPE`·
        후보 수 초과·읽기와 해석 예외는 WARN 을 찍고 그 파일을 뺀다. 고른 뒤 여는 사이에 파일이 바뀔 수 있어, 링크를 따라가지
        않고 연 파일의 fstat 로 종류·시각·크기를 다시 본다.
        """
        candidates, skipped = [], []  # skipped: (상대 경로, 이유, 같은 이유로 묶는 이름)
        for dirpath, dirnames, filenames in os.walk(self._root):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d != "node_modules")
            rel_dir = self._utf8(Path(os.path.relpath(dirpath, self._root)).as_posix())
            parts = rel_dir.split("/")
            if parts[-3:-1] == ["build", "test-results"]:
                after = gradle_after
            elif parts[-2:] == ["target", "surefire-reports"]:
                after = maven_after
            else:
                continue
            for name in sorted(filenames):
                if not (name.startswith("TEST-") and name.endswith(".xml")):
                    continue
                rel, full = self._utf8(f"{rel_dir}/{name}"), os.path.join(dirpath, name)
                try:
                    st = os.lstat(full)
                except OSError as e:
                    skipped.append((rel, self._utf8(f"{type(e).__name__}: {e}"), type(e).__name__))
                    continue
                if st.st_mtime_ns <= after:
                    continue
                if stat.S_ISLNK(st.st_mode):
                    skipped.append((rel, "심볼릭 링크다", "심볼릭 링크다"))
                elif not stat.S_ISREG(st.st_mode):
                    skipped.append((rel, "일반 파일이 아니다", "일반 파일이 아니다"))
                else:
                    candidates.append((rel, full, after))
        over = f"후보 {self.REPORT_MAX_FILES}개를 넘는다"
        skipped += [(rel, over, over) for rel, _, _ in candidates[self.REPORT_MAX_FILES:]]

        reports = []
        for rel, full, after in candidates[:self.REPORT_MAX_FILES]:
            try:
                # 링크면 열지 않고(O_NOFOLLOW), 그사이 FIFO 로 바뀌었어도 열기에서 멈추지 않는다(O_NONBLOCK).
                with os.fdopen(os.open(full, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
                    st = os.fstat(f.fileno())
                    if not stat.S_ISREG(st.st_mode):
                        skipped.append((rel, "일반 파일이 아니다", "일반 파일이 아니다"))
                        continue
                    if st.st_mtime_ns <= after:
                        continue
                    data = f.read(self.REPORT_MAX_BYTES + 1)
                if st.st_size > self.REPORT_MAX_BYTES or len(data) > self.REPORT_MAX_BYTES:
                    skipped.append((rel, "10 MiB 를 넘는다", "10 MiB 를 넘는다"))
                    continue
                if b"<!DOCTYPE" in data:  # 엔티티 확장 등 DTD 를 해석하지 않는다
                    skipped.append((rel, "<!DOCTYPE 이 있다", "<!DOCTYPE 이 있다"))
                    continue
                reports.append((rel, ET.fromstring(data)))
            except Exception as e:
                # 파일 하나의 읽기·해석 예외(지원하지 않는 인코딩 선언의 LookupError 등)는 그 파일만 뺀다.
                skipped.append((rel, self._utf8(f"{type(e).__name__}: {e}"), type(e).__name__))

        seen = {}
        for rel, reason, key in skipped:
            seen[key] = seen.get(key, 0) + 1
            if seen[key] <= self.REPORT_WARN_SAME:
                print(f"  WARN: 테스트 리포트를 읽지 않았다 — {rel}: {reason}")
        for key, n in seen.items():
            if n > self.REPORT_WARN_SAME:
                print(f"  WARN: 테스트 리포트를 읽지 않았다 — 외 {n - self.REPORT_WARN_SAME}건: {key}")
        return reports, bool(skipped)

    def _check_reports(self, marks: list, gradle_after: int, maven_after: int) -> tuple:
        """표기마다 리포트의 testcase 를 찾아 판정한다. (실패 문구 또는 None, 경고 항목 목록)을 돌려준다.

        클래스에 `.` 이 있으면 classname 전체가, 없으면 classname 의 마지막 `.` 뒤가 같아야 한다. 메서드는 name 에서 끝의 `[…]`,
        그다음 끝의 `(…)` 를 뗀 값과 비교한다. 맞은 testcase 가 (리포트 폴더, classname) 둘 이상에서 나오면 판정하지 않고 경고한다.
        실패 문구에는 XML 의 message·본문을 넣지 않는다(프롬프트와 커밋되는 상태 파일로 들어간다).
        WARN 을 찍고 뺀 리포트가 하나라도 있으면 실패를 확정하지 않고 경고로 남긴다 — 뺀 파일에 같은 표기의 다른 조합이
        있었다면 「여러 곳에서 찾음」이었을 것이다. 기준 시각 때문에 조용히 뺀 파일은 세지 않는다.
        """
        reports, unread = self._read_reports(gradle_after, maven_after)
        cases = []  # (리포트 폴더, classname, 메서드 이름, failure·error·skipped·None, 파일)
        for rel, root in reports:
            for tc in root.iter("testcase"):
                kind = next((k for k in ("failure", "error", "skipped") if tc.find(k) is not None), None)
                name = re.sub(r"\([^()]*\)$", "", re.sub(r"\[[^\[\]]*\]$", "", tc.get("name", "")))
                cases.append((rel.rsplit("/", 1)[0], tc.get("classname", ""), name, kind, rel))

        fails, warnings = [], []
        for mark in marks:
            cls, _, method = mark.partition("#")
            hit = [c for c in cases
                   if (c[1] == cls if "." in cls else c[1].rsplit(".", 1)[-1] == cls) and (not method or c[2] == method)]
            if len({(c[0], c[1]) for c in hit}) > 1:
                warnings.append(f"여러 곳에서 찾음: {mark} ({', '.join(sorted({c[0] for c in hit}))})")
            elif not hit:
                warnings.append(f"리포트에 없음: {mark}")
            else:
                bad = next((c for c in hit if c[3] in ("failure", "error")), None)
                if bad and unread:
                    warnings.append(f"실패로 보이나 확정하지 않음: {mark} (읽지 않은 리포트가 있다)")
                elif bad:
                    fails.append(f"{mark} ({bad[3]}, {bad[4]})")
                elif all(c[3] == "skipped" for c in hit):
                    warnings.append(f"전부 건너뜀: {mark}")
        if not fails:
            return None, warnings
        shown = fails[:self.REPORT_FAIL_MAX]
        if len(fails) > self.REPORT_FAIL_MAX:
            shown.append(f"외 {len(fails) - self.REPORT_FAIL_MAX}건")
        return f"{self.REPORT_FAIL_HEAD}: " + "; ".join(shown), warnings

    @staticmethod
    def _scope_match(pattern: str, path: str) -> bool:
        """「범위」 패턴이 저장소 루트 기준 경로에 맞는지. `*` 가 없으면 그 경로와 그 아래 전부에 맞는다(끝의 `/` 하나는 뗀다).
        `/` 로 나눈 요소가 정확히 `**` 면 디렉터리 0개 이상(끝이면 요소 1개 이상), 그 밖의 `*` 는 `/` 를 넘지 않는 0글자 이상.
        `?`·`[…]`·중괄호는 글자 그대로다."""
        if "*" not in pattern:
            if pattern.endswith("/"):
                pattern = pattern[:-1]
            return path == pattern or path.startswith(pattern + "/")

        ps, ss = pattern.split("/"), path.split("/")
        memo = {}  # (패턴 요소 위치, 경로 요소 위치) → 결과. `**` 가 여럿이어도 위치 쌍마다 한 번만 계산한다.

        def walk(i, j):
            if (i, j) not in memo:
                if i == len(ps):
                    hit = j == len(ss)
                elif ps[i] == "**":
                    if i == len(ps) - 1:
                        hit = len(ss) - j >= 1
                    else:
                        hit = any(walk(i + 1, k) for k in range(j, len(ss) + 1))
                elif j == len(ss) or re.fullmatch("[^/]*".join(re.escape(x) for x in ps[i].split("*")), ss[j]) is None:
                    hit = False
                else:
                    hit = walk(i + 1, j + 1)
                memo[(i, j)] = hit
            return memo[(i, j)]

        return walk(0, 0)

    def _scope_warnings(self, base: Optional[str], scope: list) -> list:
        """base 커밋 대비 지금 작업 트리(미추적 포함)의 변경 중 「범위」 밖 경로 목록. phases/ 아래는 늘 뺀다.

        _scan_criteria 와 같이 실제 index 를 복사한 임시 index 에만 git add -A 한다. 옮긴 파일은 양쪽 경로를 따로 본다.
        실패하면 예외를 던진다 — 부르는 쪽이 WARN 으로 남기고 판정은 바꾸지 않는다.
        """
        real = self._run_git("rev-parse", "--git-path", "index")
        if real.returncode != 0:
            raise RuntimeError(f"git rev-parse: {real.stderr.strip()[:200]}")
        tmp = None
        try:
            fd, tmp = tempfile.mkstemp(prefix="harness-index-")
            os.close(fd)
            os.unlink(tmp)
            real_index = Path(self._root) / real.stdout.strip()
            if real_index.exists():
                shutil.copyfile(real_index, tmp)
            env = {**os.environ, "GIT_INDEX_FILE": tmp}
            for args in (["add", "-A"], ["diff", "--cached", "--no-renames", "-z", "--name-only", base or self.EMPTY_TREE]):
                r = subprocess.run(["git", *args], cwd=self._root, env=env, capture_output=True,
                                   text=True, encoding="utf-8", errors="replace")
                if r.returncode != 0:
                    raise RuntimeError(f"git {args[0]}: {r.stderr.strip()[:200]}")
        finally:
            if tmp and os.path.exists(tmp):
                os.unlink(tmp)
        return [p for p in r.stdout.split("\0")
                if p and not p.startswith("phases/") and not any(self._scope_match(x, p) for x in scope)]

    def _record_scope_warnings(self, index: dict, step_num: int, base: Optional[str], scope: Optional[list],
                               after_build: bool = False):
        """범위 밖 변경 경고를 index 의 step 항목 scope_warnings 에 적는다(관찰만 — 판정은 바꾸지 않는다).
        세션이 이 필드를 적었어도 실행기 값으로 덮어쓴다. scope 가 None 이면(옛 양식·읽기 실패·step 파일 없음) 검사하지 않는다.
        after_build 면 빌드 전 값과 다를 때만 화면에 다시 보인다."""
        paths = []
        if scope is not None:
            try:
                paths = self._scope_warnings(base, scope)
            except Exception as e:
                # 관찰용 검사다 — 어떤 예외도 빌드·재시도·커밋·실패 기록을 막지 않게 WARN 으로 남긴다.
                print(f"  WARN: 범위 검사 실패 — {type(e).__name__}: {e}")
                paths = []
        shown = paths[:self.SCOPE_WARN_MAX]
        if len(paths) > self.SCOPE_WARN_MAX:
            shown.append(f"외 {len(paths) - self.SCOPE_WARN_MAX}건")
        items = [f"범위 밖 변경: {p}" for p in paths[:self.SCOPE_WARN_MAX]] + shown[self.SCOPE_WARN_MAX:]
        prev = None
        for s in index["steps"]:
            if s["step"] == step_num:
                prev = s.get("scope_warnings")
                if items:
                    s["scope_warnings"] = items
                else:
                    s.pop("scope_warnings", None)
        if paths and not (after_build and prev == items):
            print(f"  ⚠ 범위 밖 변경 {len(paths)}건 — " + "; ".join(shown))

    def _tree_fingerprint(self) -> Optional[str]:
        """phases/ 밖 작업 트리 상태의 해시. 뜨지 못하면 WARN 을 찍고 None.

        변경·미추적 경로는 상태 코드와 내용(일반 파일만 읽는다)을, 추적 파일 전체는 크기·mtime 을 넣는다 — git 이 같다고
        보는 쓰기(assume-unchanged·skip-worktree·줄 끝 정규화)도 잡는다. git 에 쓰지 않는다(--no-optional-locks).
        .gitignore 에 든 미추적 파일과 저장소 밖 링크 대상의 내용은 들어가지 않고, 서브모듈은 내부 내용을 비교하지 않는다
        (git 이 보고하는 상태 변화만 들어간다) — 그런 것만 바꾼 시도는 「변경 없음」으로 볼 수 있다.
        """
        try:
            r = subprocess.run(
                ["git", "--no-optional-locks", "status", "--porcelain=v1", "-z", "--untracked-files=all",
                 "--", ".", ":(exclude)phases"],
                cwd=self._root, capture_output=True,
            )
            if r.returncode != 0:
                raise RuntimeError(f"git status: {r.stderr.decode('utf-8', 'replace').strip()[:200]}")
            h = hashlib.sha256()
            entries = r.stdout.split(b"\0")
            i = 0
            while i < len(entries):
                e = entries[i]
                i += 1
                if not e:
                    continue
                paths = [e[3:]]
                if any(c in (b"R", b"C") for c in (e[:1], e[1:2])):  # -z 형식: 옮긴 항목은 원래 경로가 다음 항목으로 따로 온다
                    paths.append(entries[i])
                    i += 1
                h.update(e[:2] + b"\0")
                for rel in paths:
                    full = os.path.join(os.fsencode(self._root), rel)
                    h.update(rel + b"\0")
                    try:
                        st = os.lstat(full)
                    except FileNotFoundError:
                        h.update(b"0")
                    else:
                        if stat.S_ISLNK(st.st_mode):
                            h.update(b"L" + os.readlink(full))
                        elif stat.S_ISDIR(st.st_mode):
                            h.update(b"D")
                        elif stat.S_ISREG(st.st_mode):
                            with open(full, "rb") as f:
                                digest = hashlib.sha256(f.read()).digest()
                            h.update(b"F" + (b"x" if st.st_mode & 0o111 else b"-") + digest)
                        else:  # FIFO·소켓·장치는 열지 않는다(FIFO 는 open 에서 멈춘다)
                            h.update(b"S%o" % stat.S_IFMT(st.st_mode))
                    h.update(b"\0")
            r = subprocess.run(
                ["git", "--no-optional-locks", "ls-files", "-z", "--", ".", ":(exclude)phases"],
                cwd=self._root, capture_output=True,
            )
            if r.returncode != 0:
                raise RuntimeError(f"git ls-files: {r.stderr.decode('utf-8', 'replace').strip()[:200]}")
            h.update(b"\0ls-files\0")
            for rel in r.stdout.split(b"\0"):
                if not rel:
                    continue
                try:
                    st = os.lstat(os.path.join(os.fsencode(self._root), rel))
                    h.update(rel + b"\0%d %d\0" % (st.st_size, st.st_mtime_ns))
                except FileNotFoundError:
                    h.update(rel + b"\0-\0")
            return h.hexdigest()
        except Exception as e:
            print(f"  WARN: 변경 확인 실패 — {type(e).__name__}: {e}")
            return None

    def _commit_state(self, step_num: int, note: str):
        """phases/ 상태 파일만 커밋한다. 빌드를 통과하지 않은 코드는 staged 여도 커밋에 넣지 않고 작업 트리에 둔다."""
        # phase index 는 늘 있다(__init__ 이 확인) — 경로 목록이 비어 `--` 뒤가 빈 전체 커밋이 되지 않는다.
        # stepN-output.json 은 넣지 않는다 — .gitignore 가 무시하는 경로를 git add 에 명시하면 add 가 실패해 커밋 전체가 빠진다.
        paths = [f"phases/{self._phase_dir_name}/index.json"]
        if (Path(self._root) / "phases/index.json").exists():
            paths.append("phases/index.json")
        r = self._run_git("add", "--", *paths)
        if r.returncode != 0:
            print(f"  WARN: 상태 커밋 실패(git add): {r.stderr.strip()}")
            return
        if self._run_git("diff", "--cached", "--quiet", "--", *paths).returncode == 0:
            return
        msg = self._commit_msg(f"step {step_num} {note}")
        r = self._run_git("commit", "-m", msg, "--", *paths)
        if r.returncode == 0:
            print(f"  Commit: {msg}")
        else:
            print(f"  WARN: 상태 커밋 실패: {r.stderr.strip()}")

    def _git_ok(self, r, what: str, step_num: Optional[int], msg: str, ok=(0,)):
        """완료 경로(step 커밋·phase 완료 커밋)의 git 결과. 반환 코드가 ok 밖이면 ERROR 와 복구 방법을 찍고 exit 1.

        상태 파일은 고치지 않는다 — step 은 빌드를 통과했으니 completed 그대로 두고, 다시 실행하면 그다음부터 간다.
        step_num 이 None 이면 phase 완료 커밋이다.
        """
        if r.returncode in ok:
            return r
        print(f"  ERROR: {what} 실패(exit {r.returncode}): {(r.stderr or '').strip()}")
        print(f"    실행기가 쓰려던 커밋 메시지: {msg}")
        if step_num is None:
            print("    모든 step 은 끝났고 phase 완료 기록(completed_at)이 파일에는 적혔지만 커밋되지 않았다.")
            print("    원인을 해결한 뒤 다시 실행하면 완료 기록 커밋을 다시 시도한다.")
        else:
            files = f"phases/{self._phase_dir_name}/index.json"
            if (Path(self._root) / "phases/index.json").exists():
                files += ", phases/index.json"
            print(f"    step {step_num} 은 빌드를 통과해 completed 로 적혔지만 커밋이 끝나지 않았다. 변경은 작업 트리에 남아 있다.")
            print("    원인을 해결한 뒤 이 브랜치에서 `git status` 로 남은 변경을 확인하고, 남은 변경을 모두 직접 커밋한 다음 다시 실행하라.")
            print(f"    phases/ 아래의 상태 파일({files})과 아직 커밋되지 않은 step 파일도 넣는다. "
                  f"코드 커밋이 이미 됐으면 남은 것만 커밋하면 된다.")
            print("    세션 출력 step*-output.json 은 넣지 않는다 — 스테이징돼 있으면(`git diff --cached --name-only` 로 확인) "
                  "`git reset -q HEAD -- ':(glob)phases/**/step*-output.json'` 으로 내린다(파일은 남는다).")
            print("    변경을 버리지 마라 — 버리면 completed 로 적힌 step 의 코드가 없는 상태가 된다.")
        sys.exit(1)

    def _add_all(self, step_num: Optional[int], msg: str):
        """작업 트리 전체를 stage 하되 모든 phase 의 세션 출력 파일(stepN-output.json)은 뺀다.
        설치한 프로젝트에 무시 규칙이 없어도 커밋에 들어가지 않게 하고, 세션이 미리 stage 해 둔 것도 내린다.
        실패하면 멈춘다(_git_ok) — step_num·msg 는 그 안내에 쓴다."""
        outputs = "phases/**/step*-output.json"  # 어느 깊이든 — 다른 폴더에 남은 옛 출력도 뺀다
        self._git_ok(self._run_git("add", "-A", "--", ".", f":(exclude,glob){outputs}"),
                     "git add -A", step_num, msg)
        self._git_ok(self._run_git("reset", "-q", "HEAD", "--", f":(glob){outputs}"),
                     f"세션 출력 파일 내리기(git reset -q HEAD -- ':(glob){outputs}')", step_num, msg)

    def _staged(self, step_num: Optional[int], msg: str) -> bool:
        """stage 된 변경이 있는지. git diff --cached --quiet 의 0 = 없음, 1 = 있음, 그 밖은 실패라 멈춘다."""
        r = self._git_ok(self._run_git("diff", "--cached", "--quiet"), "staged 변경 확인(git diff --cached)",
                         step_num, msg, ok=(0, 1))
        return r.returncode == 1

    def _commit_step(self, step_num: int, step_name: str):
        index_rel = f"phases/{self._phase_dir_name}/index.json"

        msg = self._commit_msg(f"step {step_num} {step_name}")
        self._add_all(step_num, msg)
        self._git_ok(self._run_git("reset", "HEAD", "--", index_rel),
                     f"phase index 내리기(git reset {index_rel})", step_num, msg)

        if self._staged(step_num, msg):
            self._git_ok(self._run_git("commit", "-m", msg), "코드 커밋", step_num, msg)
            print(f"  Commit: {msg}")

        msg = self._commit_msg(f"step {step_num} 산출물 기록")
        self._add_all(step_num, msg)
        if self._staged(step_num, msg):
            self._git_ok(self._run_git("commit", "-m", msg), "산출물 기록 커밋", step_num, msg)

    # --- top-level index ---

    def _update_top_index(self, status: str):
        if not self._top_index_file.exists():
            return
        top = self._read_json(self._top_index_file)
        ts = self._stamp()
        for phase in top.get("phases", []):
            if phase.get("dir") == self._phase_dir_name:
                phase["status"] = status
                ts_key = {"completed": "completed_at", "error": "failed_at", "blocked": "blocked_at"}.get(status)
                if ts_key:
                    phase[ts_key] = ts
                break
        self._write_json(self._top_index_file, top)

    # --- guardrails & context ---

    def _load_guardrails(self) -> str:
        sections = []
        claude_md = ROOT / "CLAUDE.md"
        if claude_md.exists():
            sections.append(f"## 프로젝트 규칙 (CLAUDE.md)\n\n{claude_md.read_text()}")
        # 실행·테스트·컴파일 커맨드는 이 파일에만 있다 — 값을 고르지 않고 원문 그대로 한 번 싣는다.
        spec_file = ROOT / self.SPEC_FILE
        if spec_file.is_file():
            spec_text = spec_file.read_text(encoding="utf-8").rstrip("\n")
            sections.append(f"## 커맨드 ({self.SPEC_FILE})\n\n```json\n{spec_text}\n```")
        docs_dir = ROOT / "docs"
        if docs_dir.is_dir():
            for doc in sorted(docs_dir.glob("*.md")):
                sections.append(f"## {doc.stem}\n\n{doc.read_text()}")
        return "\n\n---\n\n".join(sections) if sections else ""

    def _load_build_command(self) -> str:
        """`.claude/harness.json` 의 빌드 커맨드를 꺼낸다(검사는 _load_build_command_from_spec).

        파일이 없으면 멈춘다 — CLAUDE.md 의 옛 커맨드 블록은 있어도, 채워져 있어도 읽지 않는다.
        """
        spec_file = Path(self._root) / self.SPEC_FILE
        if spec_file.exists():
            return self._load_build_command_from_spec(spec_file)
        print(f"  ERROR: {self.SPEC_FILE} 이 없다 — 빌드 커맨드를 읽을 수 없다.")
        print("  CLAUDE.md 의 `## 명령어` 블록은 더 읽지 않는다. /bootstrap 을 실행하거나 README 「커맨드 데이터 파일」 꼴로 직접 만들어 커밋하라.")
        sys.exit(1)

    SPEC_FILE = ".claude/harness.json"
    BUILD_STATUSES = ("verified", "unverified", "no-tests")

    def _load_build_command_from_spec(self, spec_file: Path) -> str:
        """`.claude/harness.json` 의 commands.build 와 build_status(없으면 verified)만 읽는다. 다른 키는 보지 않는다.

        상태는 필드로만 본다 — 값 안의 `미검증`·`테스트 미실행` 글자는 판정에 쓰지 않는다.
        """
        def stop(reason: str):
            print(f"  ERROR: {self.SPEC_FILE} 빌드 커맨드를 쓸 수 없다 — {reason}")
            print(f"  /bootstrap 을 먼저 실행하라.")
            sys.exit(1)

        try:
            spec = json.loads(spec_file.read_text(encoding="utf-8"))
        except OSError as e:  # 디렉터리·읽기 권한 없음
            stop(f"파일을 읽을 수 없다: {e}")
        except ValueError as e:
            stop(f"JSON 으로 읽을 수 없다: {e}")
        if not isinstance(spec, dict):
            stop("최상위가 객체가 아니다")
        commands = spec.get("commands")
        build = commands.get("build") if isinstance(commands, dict) else None
        if not isinstance(build, str) or not build.strip():
            stop(f"commands.build 가 비어 있지 않은 문자열이 아니다: {json.dumps(build, ensure_ascii=False)}")
        if "\n" in build or "\r" in build:
            stop(f"commands.build 에 줄바꿈이 있다 — 커맨드는 한 줄로 적는다: {json.dumps(build, ensure_ascii=False)}")
        status = spec.get("build_status", "verified")
        if status not in self.BUILD_STATUSES:
            stop(f"build_status 가 {' · '.join(self.BUILD_STATUSES)} 중 하나가 아니다: {json.dumps(status, ensure_ascii=False)}")

        if build.lstrip().startswith("#"):
            stop(f"커맨드 없이 주석만 있다: {build}")
        if re.search(r"\{[가-힣 ]+\}", build):
            stop(f"placeholder 그대로다: {build}")
        if status == "unverified":
            stop(f"build_status 가 `unverified` 다: {build}")

        if "check" in commands:
            # 선택 키 — 있으면 빌드 값과 같은 규칙. null 도 「있는 키」라 멈춘다.
            def stop_check(reason: str):
                print(f"  ERROR: {self.SPEC_FILE} 검사 커맨드를 쓸 수 없다 — {reason}")
                print(f"  /bootstrap 을 먼저 실행하라.")
                sys.exit(1)

            check = commands["check"]
            if not isinstance(check, str) or not check.strip():
                stop_check(f"commands.check 가 비어 있지 않은 문자열이 아니다: {json.dumps(check, ensure_ascii=False)}")
            if "\n" in check or "\r" in check:
                stop_check(f"commands.check 에 줄바꿈이 있다 — 커맨드는 한 줄로 적는다: {json.dumps(check, ensure_ascii=False)}")
            if check.lstrip().startswith("#"):
                stop_check(f"커맨드 없이 주석만 있다: {check}")
            if re.search(r"\{[가-힣 ]+\}", check):
                stop_check(f"placeholder 그대로다: {check}")
            self._check_cmd = check

        if status == "no-tests":
            print(f"  WARN: {self.SPEC_FILE} 의 build_status 가 `no-tests` 다 — AC 빌드는 테스트를 돌리지 않는다: {build}")
            self._build_runs_tests = False
        return build

    def _load_allowed_tools(self) -> list:
        """기본 허용 목록 뒤에 phase index 의 선택 필드 allowed_tools(문자열 배열)를 붙인다."""
        extra = self._read_json(self._index_file).get("allowed_tools", [])
        if not isinstance(extra, list) or not all(isinstance(x, str) for x in extra):
            print(f"ERROR: {self._index_file} 의 allowed_tools 는 문자열 배열이어야 한다 — 받은 값: {json.dumps(extra, ensure_ascii=False)}")
            sys.exit(1)
        # 빈 값·'-' 로 시작하는 값은 claude 인자 해석에서 옵션으로 읽혀 권한 플래그를 바꿀 수 있다.
        bad = [x for x in extra if not x.strip() or x.lstrip().startswith("-")]
        if bad:
            print(f"ERROR: {self._index_file} 의 allowed_tools 에 빈 값이나 '-' 로 시작하는 값이 있다: {bad}")
            sys.exit(1)
        return self.DEFAULT_ALLOWED_TOOLS + extra

    def _permission_denials(self, stdout: str) -> list:
        """세션 출력 JSON 의 permission_denials 를 「도구: 명령 또는 경로」 요약 목록으로. 읽지 못하면 WARN 후 빈 목록.
        tool_input 전체는 남기지 않는다 — Write 는 파일 내용을 통째로 담고, phase index 는 커밋된다.
        관찰용 검사다 — 어떤 예외도 세션 커밋 감지·판정·빌드를 막지 않게 WARN 으로 남긴다(판정 기준 검사와 같다)."""
        try:
            data = json.loads(stdout)
            denials = data["permission_denials"]
            if not isinstance(denials, list) or not all(isinstance(d, dict) for d in denials):
                raise TypeError("permission_denials 가 객체 배열이 아니다")
            items = []
            for d in denials:
                tool = str(d.get("tool_name", "?"))
                inp = d.get("tool_input") if isinstance(d.get("tool_input"), dict) else {}
                target = next((inp[k] for k in ("command", "file_path", "path", "url", "pattern")
                               if isinstance(inp.get(k), str)), "")
                item = " ".join(f"{tool}: {target}".split()) if target else tool
                if len(item) > self.DENIAL_ITEM_MAX:
                    item = item[:self.DENIAL_ITEM_MAX - 1] + "…"
                # JSON 의 단독 서로게이트(\ud800 등)는 UTF-8 로 쓸 수 없다 — 출력 파일·index 쓰기가 끊기지 않게 바꾼다.
                items.append(item.encode("utf-8", "replace").decode("utf-8"))
            return items
        except Exception as e:
            print(f"  WARN: 권한 거부 기록을 읽지 못했다 — {type(e).__name__}: {e}")
            return []

    def _usage(self, stdout: str) -> Optional[dict]:
        """세션 결과 JSON 의 사용량 요약(모델·턴·시간·토큰·비용·세션 ID). 읽지 못하거나 필드가 없으면 WARN 후 None.
        관찰용 기록이다 — 판정·재시도·커밋에 쓰지 않는다(_permission_denials 와 같다). index.json 에는 넣지 않는다."""
        try:
            data = json.loads(stdout)
            u = data["usage"]
            if not isinstance(data["modelUsage"], dict):
                raise TypeError("modelUsage 가 객체가 아니다")
            usage = {
                "models": list(data["modelUsage"]),
                "num_turns": data["num_turns"], "duration_ms": data["duration_ms"],
                "input_tokens": u["input_tokens"], "cache_creation_input_tokens": u["cache_creation_input_tokens"],
                "cache_read_input_tokens": u["cache_read_input_tokens"], "output_tokens": u["output_tokens"],
                "total_cost_usd": data["total_cost_usd"], "session_id": data["session_id"],
            }
            bad = [k for k in self.USAGE_INT_KEYS if type(usage[k]) is not int]
            if type(usage["total_cost_usd"]) not in (int, float):
                bad.append("total_cost_usd")
            if not isinstance(usage["session_id"], str):
                bad.append("session_id")
            if bad:
                raise TypeError(f"값의 형식이 다르다: {', '.join(bad)}")
            return usage
        except Exception as e:
            print(f"  WARN: 사용량을 읽지 못했다 — {type(e).__name__}: {e}")
            return None

    @staticmethod
    def _usage_line(u: dict) -> str:
        return (f"  사용량: {', '.join(u['models'])} · {u['num_turns']}턴 · {u['duration_ms'] // 1000}초 · "
                f"입력 {u['input_tokens']} / 캐시쓰기 {u['cache_creation_input_tokens']} / "
                f"캐시읽기 {u['cache_read_input_tokens']} / 출력 {u['output_tokens']} · ${u['total_cost_usd']:.2f}")

    @staticmethod
    def _build_step_context(index: dict) -> str:
        lines = [
            f"- Step {s['step']} ({s['name']}): {s['summary']}"
            for s in index["steps"]
            if s["status"] == "completed" and s.get("summary")
        ]
        if not lines:
            return ""
        return "## 이전 Step 산출물\n\n" + "\n".join(lines) + "\n\n"

    def _build_preamble(self, guardrails: str, step_context: str,
                        prev_error: Optional[str] = None) -> str:
        retry_section = ""
        if prev_error:
            retry_section = (
                f"\n## ⚠ 이전 시도 실패 — 아래 에러를 보고 고친다\n\n"
                f"{prev_error}\n\n"
                f"위에 적힌 막다른 길(해 본 방법과 안 된 이유)은 같은 조건에서 다시 시도하지 마라. "
                f"안 된 이유가 지금은 해당하지 않으면 다시 써도 된다. 판정은 아래 작업 규칙 5번 순서 그대로다. "
                f"이번 시도를 \"blocked\"로 끝내면 \"blocked_reason\"에, \"error\"로 끝내면 \"error_message\"에 "
                f"앞 시도의 막다른 길 중 아직 유효한 것을 짧게 이어 적어라. 실행기는 직전 실패 한 건만 다음 시도에 넘긴다.\n\n"
                f"---\n\n"
            )
        return (
            f"당신은 {self._project} 프로젝트의 개발자입니다. 아래 step을 수행하세요.\n\n"
            # 실행기가 무엇으로 다시 검증하는지 알린다 — 프로젝트 규칙 전문이 길어도 묻히지 않게 그보다 앞에 둔다.
            f"이 step이 \"completed\"로 끝나면 실행기가 이 커맨드를 프로젝트 루트에서 다시 돌려 통과해야 완료로 확정한다: "
            f"`{self._build_cmd}`\n"
            # 세션이 「직접 돌려야 하는 필수 검증」으로 읽어 권한 거부 때 blocked 를 적지 않게, 실행기가 돌린다고 밝힌다.
            + (f"빌드가 통과하면 실행기가 이 검사 커맨드도 돌리고, exit 0 이어야 완료로 확정한다(실행기가 하는 일이다 — "
               f"이 세션이 직접 돌릴 의무는 없고, \"blocked\" 판정은 step 파일 기준 그대로다): `{self._check_cmd}`\n"
               if self._check_cmd is not None else "")
            + f"이 세션의 세션 한도는 시작 뒤 {self.SESSION_TIMEOUT // 60}분이다. 넘으면 실행기가 세션을 끝내고, 재시도 없이 error로 기록된다 — 작업·AC 실행·상태 기록을 모두 이 안에 끝낸다.\n"
            + f"\n{guardrails}\n\n---\n\n"
            f"{step_context}{retry_section}"
            f"## 작업 규칙\n\n"
            f"1. 이전 step에서 작성된 코드를 확인하고 일관성을 유지하라.\n"
            f"2. 이 step에 명시된 작업만 수행하라. 추가 기능이나 파일을 만들지 마라.\n"
            f"3. 기존 테스트를 깨뜨리지 마라.\n"
            f"4. AC(Acceptance Criteria) 검증을 직접 실행하라. AC 커맨드는 적힌 그대로 한 줄만 실행한다 — "
            f"파이프(`|`)·`;`·`&&`·리다이렉션(`>`)·`cd`·서브셸로 다른 명령과 잇거나 감싸지 않는다. "
            f"이유: 다른 명령과 잇거나 감싸면 그 호출 전체가 권한 제한으로 거부될 수 있다. "
            f"출력이나 결과 파일은 커맨드가 끝난 뒤 따로 읽는다.\n"
            f"5. /phases/{self._phase_dir_name}/index.json의 해당 step status를 업데이트하라. 위에서부터 차례로 판정한다:\n"
            f"   - step 파일에 「멈출 조건」이 있고 그중 하나에 해당하거나, 사용자 개입이 필요한 경우 (API 키, 인증, 수동 설정 등) "
            f"→ \"blocked\" + \"blocked_reason\"(해당 조건과 실제로 본 것. 해 본 방법이 있으면 그 방법과 안 된 이유. "
            f"아직 확인하지 못한 것이나 실행하지 못한 검증이 있으면 실제로 본 것과 구분해 `미확인: …` 으로) "
            f"기록 후 즉시 중단. AC가 통과해도 \"completed\"를 적지 않는다\n"
            f"   - AC 통과 → \"completed\" + \"summary\"(산출물과 확인한 결과를 줄바꿈 없이 한 줄로, 다음 step이 알아야 하는 것만). "
            f"step의 Acceptance Criteria에 「보여야 하는 것」이 있으면 그것을 직접 확인한 뒤에만 \"completed\"를 적는다. "
            f"AC를 확인하지 못했거나, 「보여야 하는 것」이 있는데 그것을 확인하지 못했으면 \"completed\"가 아니다 — "
            f"`미확인` 으로 대신하지 않는다. "
            f"해 봤는데 안 된 방법 중 다음 step이 알아야 하는 것이 있으면 `막다른 길: 방법 — 안 된 이유` 로 적는다. "
            f"완료 기준 밖에서 확인하지 못한 것이 있으면 summary 맨 끝에 `미확인: …` 으로 적는다"
            f"(둘 다 적으면 `막다른 길: …` 다음에 `미확인: …`). "
            f"확인하지 않은 것을 확인한 것처럼 적지 않는다. "
            f"해당하는 것이 없으면 적지 않는다(`미확인: 없음` 을 채우지 않는다)\n"
            f"   - {self.MAX_RETRIES}회 수정 시도 후에도 실패 → \"error\" + \"error_message\"(마지막 에러. 해 본 방법이 있으면 그 방법과 안 된 이유. "
            f"아직 확인하지 못한 것이나 실행하지 못한 검증이 있으면 실제로 본 것과 구분해 `미확인: …` 으로) 기록\n"
            f"6. 커밋하지 마라. 실행기가 AC 빌드를 다시 돌려 통과하면 커밋한다.\n"
            f"7. 권한이 거부된 명령을 다른 방법으로 우회하지 마라. "
            f"다른 명령과 이어 붙이거나 감싸서 거부된 것이면, 허용된 커맨드를 단독으로 다시 실행하는 것은 우회가 아니다. "
            f"그 거부 때문에 필수 작업이나 검증을 진행할 수 없으면 "
            f"5번에 따라 중단하고 \"blocked_reason\" 에 거부된 명령을 적어라.\n\n---\n\n"
        )

    # --- Claude 호출 ---

    def _invoke_claude(self, step: dict, preamble: str, attempt: int) -> dict:
        step_num, step_name = step["step"], step["name"]
        step_file = self._phase_dir / f"step{step_num}.md"

        if not step_file.exists():
            print(f"  ERROR: {step_file} not found")
            sys.exit(1)

        prompt = preamble + step_file.read_text()
        # 세션이 띄운 빌드·셸이 시간 초과 뒤에도 남지 않게 별도 프로세스 그룹으로 띄운다(_run_build 와 같은 이유).
        proc = subprocess.Popen(
            # --allowedTools 는 값을 여럿 받는다 — 다음 옵션(--output-format)이 목록을 끝내므로 순서를 바꾸지 않는다.
            ["claude", "-p", "--permission-mode", "acceptEdits", "--permission-prompts", "none",
             "--allowedTools", *self._allowed_tools,
             "--output-format", "json", prompt],
            cwd=self._root, start_new_session=True,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        timed_out = False
        try:
            stdout, stderr = proc.communicate(timeout=self.SESSION_TIMEOUT)
        except subprocess.TimeoutExpired:
            timed_out = True
            self._kill_group(proc)
            try:
                stdout, stderr = proc.communicate(timeout=self.DRAIN_TIMEOUT)
            except subprocess.TimeoutExpired:
                proc.stdout.close()
                proc.stderr.close()
                proc.wait()
                stdout, stderr = "", ""
        except BaseException:
            self._kill_group(proc)
            proc.wait()
            raise

        if timed_out:
            print(f"\n  WARN: {self.SESSION_TIMEOUT_HEAD}({self.SESSION_TIMEOUT}초) — 세션 프로세스 그룹을 끝냈다")
        elif proc.returncode != 0:
            print(f"\n  WARN: Claude가 비정상 종료됨 (code {proc.returncode})")
            if stderr:
                print(f"  stderr: {stderr[:500]}")

        # 시간 초과면 결과 JSON 이 없다. 인자를 모르는 옛 CLI 도 출력이 없어 읽지 않는다(_execute_single_step 이 멈춘다).
        no_result = timed_out or self._unknown_option(proc.returncode, stdout, stderr)
        output = {
            "step": step_num, "name": step_name,
            "exitCode": proc.returncode, "timedOut": timed_out,
            "stdout": stdout, "stderr": stderr,
            "permissionDenials": [] if no_result else self._permission_denials(stdout),
            "usage": None if no_result else self._usage(stdout),
        }
        out_path = self._phase_dir / f"step{step_num}-output.json"
        attempt_path = self._phase_dir / f"step{step_num}-attempt{attempt}-output.json"
        switched = self._session_branch is not self._UNCHECKED and self._git_state()[1] != self._session_branch
        if switched or not self._phase_dir.is_dir():
            # 세션이 브랜치를 바꿨다 — 다른 브랜치의 작업 트리에 파일을 만들거나 덮어쓰지 않는다.
            print(f"  WARN: 세션이 브랜치를 바꿨거나 {self._phase_dir} 가 없어 세션 출력을 저장하지 않았다")
            return output
        # 시도별 파일은 남기고, stepN-output.json 은 지금처럼 마지막 시도 내용으로 덮어쓴다.
        for path in (attempt_path, out_path):
            with open(path, "w") as f:
                json.dump(output, f, indent=2, ensure_ascii=False)

        return output

    @staticmethod
    def _unknown_option(returncode, stdout, stderr) -> Optional[str]:
        """claude 가 호출 인자를 몰라 시작도 못 했으면 그 stderr 줄을 돌려준다.
        claude 의 문구(`error: unknown option '…'`)로 시작하는 줄만 본다 — 다른 프로그램의 진단은 옛 CLI 가 아니다."""
        if returncode == 0 or (stdout or "").strip():
            return None
        return next((l.strip() for l in (stderr or "").splitlines() if l.startswith("error: unknown option")), None)

    def _run_build(self) -> Optional[str]:
        """빌드 커맨드를 돌린다. 통과면 None, 실패·시간 초과면 다음 시도에 넘길 에러 문구."""
        print(f"  AC 빌드: {self._build_cmd}")
        proc = subprocess.Popen(
            self._build_cmd, shell=True, cwd=self._root, start_new_session=True,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace",
        )
        try:
            out, _ = proc.communicate(timeout=self.BUILD_TIMEOUT)
            head = f"AC 빌드 실패(exit {proc.returncode})"
        except subprocess.TimeoutExpired:
            # shell 만 죽이면 그 아래 빌드(JVM 등)가 남아 다음 시도와 겹친다 — 프로세스 그룹째 끝낸다.
            self._kill_group(proc)
            head = f"{self.BUILD_TIMEOUT_HEAD}({self.BUILD_TIMEOUT}초)"
            try:
                out, _ = proc.communicate(timeout=self.DRAIN_TIMEOUT)
            except subprocess.TimeoutExpired:
                # 그룹 밖으로 나간 프로세스가 출력 파이프를 쥐고 있다 — 출력 없이 진행한다.
                proc.stdout.close()
                proc.wait()  # 직접 자식은 이미 SIGKILL 을 받았다.
                out = ""
                head += f" — 출력 회수 {self.DRAIN_TIMEOUT}초 초과, 그룹 밖 프로세스가 파이프를 쥐고 있다"
        except BaseException:
            # 빌드는 별도 세션이라 실행기의 Ctrl-C 를 받지 못한다 — 실행기가 멈추면 함께 끝낸다.
            self._kill_group(proc)
            proc.wait()
            raise
        else:
            if proc.returncode == 0:
                return None
        return f"{head}: {self._build_cmd}\n{self._tail(out)}"

    def _run_check(self) -> Optional[str]:
        """검사 명령을 빌드와 같은 방법으로 돌린다. 통과면 None, 실패·시간 초과면 다음 시도에 넘길 에러 문구."""
        print(f"  AC 검사: {self._check_cmd}")
        proc = subprocess.Popen(
            self._check_cmd, shell=True, cwd=self._root, start_new_session=True,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace",
        )
        try:
            out, _ = proc.communicate(timeout=self.CHECK_TIMEOUT)
            head = f"AC 검사 실패(exit {proc.returncode})"
        except subprocess.TimeoutExpired:
            self._kill_group(proc)
            head = f"{self.CHECK_TIMEOUT_HEAD}({self.CHECK_TIMEOUT}초)"
            try:
                out, _ = proc.communicate(timeout=self.DRAIN_TIMEOUT)
            except subprocess.TimeoutExpired:
                proc.stdout.close()
                proc.wait()
                out = ""
                head += f" — 출력 회수 {self.DRAIN_TIMEOUT}초 초과, 그룹 밖 프로세스가 파이프를 쥐고 있다"
        except BaseException:
            self._kill_group(proc)
            proc.wait()
            raise
        else:
            if proc.returncode == 0:
                return None
        return f"{head}: {self._check_cmd}\n{self._tail(out)}"

    def _tail(self, out: str) -> str:
        """출력의 끝 BUILD_TAIL_LINES 줄. 더 길었으면 잘렸다는 한 줄을 앞에 붙인다."""
        lines = out.splitlines()
        tail = "\n".join(lines[-self.BUILD_TAIL_LINES:])
        if len(lines) > self.BUILD_TAIL_LINES:
            return f"(출력 {len(lines)}줄 중 마지막 {self.BUILD_TAIL_LINES}줄)\n{tail}"
        return tail

    @staticmethod
    def _kill_group(proc: subprocess.Popen):
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass  # 그룹이 이미 끝났다.

    # --- 헤더 & 검증 ---

    def _print_header(self):
        print(f"\n{'='*60}")
        print(f"  Harness Step Executor")
        print(f"  Phase: {self._phase_name} | Steps: {self._total}")
        if self._auto_push:
            print(f"  Auto-push: enabled")
        print(f"{'='*60}")

    def _check_blockers(self):
        index = self._read_json(self._index_file)
        steps = index.get("steps")
        if isinstance(steps, list) and len(steps) != self._total:
            # 머리 줄은 브랜치 전환 전 index 로 찍는다 — 전환한 브랜치의 index 에서 센 수가 다르면 알리고 맞춘다.
            print(f"  Steps: {len(steps)} (브랜치 {self._branch_name()} 의 index 기준)")
            self._total = len(steps)
        self._check_index(index)

    STATUSES = ("pending", "completed", "error", "blocked")

    def _index_error(self, text: str):
        print(f"\n  ERROR: {text}")
        print(f"  phases/{self._phase_dir_name}/index.json 을 고친 뒤 다시 실행하라.")
        sys.exit(1)

    def _check_index(self, index: dict):
        """구조 → 겹친 번호 → status 순서로 보고 처음 걸린 것에서 멈춘다.
        status: step 순서대로 error → exit 1, blocked → exit 2, 넷 밖 값·status 없음 → exit 1. 그 밖은 모두 exit 1.
        시작 때와 실행 루프의 매 바퀴에 부른다 — 세션이 다른 step 의 status·번호를 바꿔도 다음 step 전에 멈춘다."""
        self._check_index_shape(index)
        for s in index["steps"]:
            if s.get("status") == "error":
                print(f"\n  ✗ Step {s['step']} ({s.get('name')}) failed.")
                print(f"  Error: {s.get('error_message', 'unknown')}")
                print(f"  Fix and reset status to 'pending' to retry.")
                sys.exit(1)
            if s.get("status") == "blocked":
                print(f"\n  ⏸ Step {s['step']} ({s.get('name')}) blocked.")
                print(f"  Reason: {s.get('blocked_reason', 'unknown')}")
                print(f"  Resolve and reset status to 'pending' to retry.")
                sys.exit(2)
            if s.get("status") not in self.STATUSES:
                if "status" in s:
                    what = f"의 status 가 {json.dumps(s['status'], ensure_ascii=False)} 이다"
                else:
                    what = "에 status 가 없다"
                self._index_error(f"Step {s['step']} ({s.get('name')}) {what} — "
                                  f"pending·completed·error·blocked 중 하나여야 한다.")

    def _check_index_shape(self, index: dict):
        """구조 → 겹친 번호만 본다. 구조: steps 는 리스트, 항목은 객체, step 은 bool 이 아닌 정수. 빈 리스트는 통과한다.
        세션 직후에도 부른다 — 실행기가 step 번호로 찾아 쓰기 전에 멈춘다(status 는 세션이 적은 값대로 판정 경로로 간다)."""
        steps = index.get("steps")
        if not isinstance(steps, list):
            self._index_error("steps 가 리스트가 아니다.")
        for i, s in enumerate(steps):
            if not isinstance(s, dict):
                self._index_error(f"steps[{i}] 가 객체가 아니다.")
            if "step" not in s:
                self._index_error(f"steps[{i}] 에 step 이 없다.")
            if not isinstance(s["step"], int) or isinstance(s["step"], bool):
                self._index_error(f"steps[{i}] 의 step 이 정수가 아니다: {json.dumps(s['step'], ensure_ascii=False)}")
        nums = [s["step"] for s in steps]
        dup = list(dict.fromkeys(str(n) for n in nums if nums.count(n) > 1))
        if dup:
            self._index_error(f"겹친 step 번호: {', '.join(dup)} — step 번호는 index 안에서 하나씩이어야 한다.")

    def _ensure_created_at(self):
        index = self._read_json(self._index_file)
        if "created_at" not in index:
            index["created_at"] = self._stamp()
            self._write_json(self._index_file, index)

    # --- 실행 루프 ---

    def _execute_single_step(self, step: dict, guardrails: str) -> bool:
        """단일 step 실행 (재시도 포함). 완료되면 True, 실패/차단이면 sys.exit 로 끝난다."""
        step_num, step_name = step["step"], step["name"]
        # 분모도 분자와 같은 index 에서 센다 — self._total 은 브랜치 전환 전에 읽은 값이다.
        steps_now = self._read_json(self._index_file)["steps"]
        done, total = sum(1 for s in steps_now if s["status"] == "completed"), len(steps_now)
        prev_error = None
        # 판정 기준 경고는 step 시작 HEAD 대비 누적 변경으로 본다.
        step_base = self._git_state()[0]
        # 범위 밖 변경 경고의 「범위」는 첫 세션 전에 한 번 읽어 고정한다 — 세션이 step 파일을 고쳐도 검사는 이 값으로 한다.
        # 프롬프트용 읽기(_invoke_claude, 시도마다)와 따로 읽는다. step 파일이 없으면 범위 검사만 건너뛴다.
        # 리포트 대조 표기도 같은 때 한 번 읽어 고정한다 — 「범위」 칸이 잘못돼도 표기는 읽는다.
        scope = None
        marks = []
        try:
            step_file = self._phase_dir / f"step{step_num}.md"
            if step_file.exists():
                text = step_file.read_text(encoding="utf-8")
                marks = self._read_test_marks(text)
                scope = self._read_scope(text)
        except Exception as e:
            print(f"  WARN: 범위 검사 실패 — {type(e).__name__}: {e}")

        no_field = object()
        step_start = None  # Gradle 리포트 기준 시각 — 첫 시도 세션 직전에 한 번 잰다.
        for attempt in range(1, self.MAX_RETRIES + 1):
            index = self._read_json(self._index_file)
            tools_before = index.get("allowed_tools", no_field)
            nums_before = [s["step"] for s in index["steps"]]  # 세션 뒤 번호 목록과 자리 순서까지 비교한다
            step_context = self._build_step_context(index)
            preamble = self._build_preamble(guardrails, step_context, prev_error)

            tag = f"Step {step_num} ({done}/{total} done): {step_name}"
            if attempt > 1:
                tag += f" [retry {attempt}/{self.MAX_RETRIES}]"

            # 세션 커밋 감지는 시도마다 직전 값과 비교한다 — 앞 시도의 빌드가 HEAD 를 바꿨어도 다음 세션 탓으로 돌리지 않는다.
            git_before = self._git_state()
            self._session_branch = git_before[1]
            if attempt == 1:
                # 지난 실행의 시도별 출력이 남으면 이번 실행의 시도와 섞인다 — 이 step 의 것만 지운다(실행기가 쓴 세션 출력 파일이고 커밋에서 빠진다).
                for old in self._phase_dir.glob(f"step{step_num}-attempt*-output.json"):
                    old.unlink()
            # 세션이 phases/ 밖을 바꿨는지는 시도마다 세션 직전·직후로 본다(빌드 전). 다른 프로세스가 쓴 것도 변경으로 본다.
            tree_before = self._tree_fingerprint()
            # Gradle 은 입력이 그대로면 :test 가 UP-TO-DATE 라 리포트를 다시 쓰지 않는다(세션이 먼저 빌드했거나 앞 시도에서
            # 같은 입력으로 돌았을 때). 테스트를 다시 돌리면 옛 XML 을 지우므로, 빌드 exit 0 뒤 남은 XML 은 지금 입력의 결과다.
            if step_start is None:
                step_start = time.time_ns()
            with progress_indicator(tag) as pi:
                out = self._invoke_claude(step, preamble, attempt)
            elapsed = int(pi.elapsed)
            # 진행 표시가 끝난 뒤 찍는다 — 터미널에서 표시 줄과 섞이지 않게.
            if out.get("usage"):
                print(self._usage_line(out["usage"]))
            tree_after = self._tree_fingerprint()

            git_after = self._git_state()
            violation = self._session_git_violation(git_before, git_after)
            if git_before[1] != git_after[1]:
                # 브랜치가 바뀐 트리에는 phase 상태를 쓰지도 커밋하지도 않는다. 되돌리기는 사용자가 한다.
                print(f"  ✗ Step {step_num}: {step_name} — {violation}")
                back = git_before[1] or f"--detach {git_before[0]}"
                print(f"    index·커밋에 기록하지 않았다. `git switch {back}` 로 돌아가 정리한 뒤 다시 실행하라.")
                sys.exit(1)

            bad_cli = None if out.get("timedOut") or violation else self._unknown_option(
                out.get("exitCode"), out.get("stdout"), out.get("stderr"))
            if bad_cli:
                # 세션이 시작도 못 했다 — 환경 문제라 재시도해도 같다. step 상태는 건드리지 않는다(올린 뒤 그대로 다시 실행).
                print(f"  ✗ Step {step_num}: {step_name} — 설치된 Claude Code 가 실행기 호출 인자를 모른다: {bad_cli}")
                print(f"    `claude --version` 을 확인하고 Claude Code {self.MIN_CLAUDE_VERSION} 이상으로 올린 뒤 다시 실행하라.")
                sys.exit(1)

            session_err = None
            if out.get("timedOut"):
                session_err = f"{self.SESSION_TIMEOUT_HEAD}({self.SESSION_TIMEOUT}초)"
            if violation:
                note = ""
                if not out.get("timedOut"):
                    try:
                        disk = next(s for s in self._read_json(self._index_file)["steps"] if s["step"] == step_num)
                        if disk.get("status") == "blocked":
                            note = f" — 세션은 blocked 로 보고: {disk.get('blocked_reason', '')}"
                    except (OSError, ValueError, StopIteration, TypeError, KeyError, AttributeError):
                        pass  # 세션이 index 를 깨뜨렸다 — 사유 없이 위반만 적는다.
                session_err = "; ".join(x for x in (violation + note, session_err) if x)
            if session_err:
                # 끝나지 않았거나 규칙을 어긴 세션이 적은 completed·blocked·summary 는 믿지 않는다. 쓰다 잘린 index 일 수도
                # 있어 다시 읽지 않고, 세션 호출 전에 읽어 둔 index 에 기록한다.
                status = "session-error"
                for s in index["steps"]:
                    if s["step"] == step_num:
                        s.pop("summary", None)
                        s.pop("report_warnings", None)  # 리포트 대조 경고는 완료되는 시도의 값만 남긴다
            else:
                index = self._read_json(self._index_file)
                # 세션이 다른 step 의 번호를 겹치게 바꿨으면 아래에서 step 번호로 찾아 쓰는 값이 두 항목에 들어간다 —
                # 쓰기·빌드·커밋 전에 멈춘다. status 는 보지 않는다(세션이 적은 blocked·error 는 아래 판정으로 간다).
                self._check_index_shape(index)
                # 겹치지 않게 맞바꾸거나 지우거나 덧붙인 번호도 실행기가 엉뚱한 항목에 쓰게 만든다 — 같은 때 멈춘다.
                nums_after = [s["step"] for s in index["steps"]]
                if nums_after != nums_before:
                    self._index_error(f"세션이 step 번호 목록을 바꿨다 — 세션 전 {json.dumps(nums_before)}, "
                                      f"세션 뒤 {json.dumps(nums_after)}.")
                status = next((s.get("status", "pending") for s in index["steps"] if s["step"] == step_num), "pending")
                # 리포트 대조 경고는 완료되는 시도의 값만 남긴다 — 아래 되돌리기 쓰기를 포함해 index 를 쓰기 전에 지운다.
                for s in index["steps"]:
                    if s["step"] == step_num:
                        s.pop("report_warnings", None)
                # 세션이 자기 권한 목록을 넓혀 다음 실행에 남기지 못하게 세션 전 값으로 되돌린다(판정은 그대로).
                # session_err 경로는 세션 전 index 를 쓰므로 따로 되돌릴 것이 없다.
                if index.get("allowed_tools", no_field) != tools_before:
                    if tools_before is no_field:
                        index.pop("allowed_tools", None)
                    else:
                        index["allowed_tools"] = tools_before
                    self._write_json(self._index_file, index)
                    print("  ⚠ 세션이 allowed_tools 를 바꿨다 — 세션 전 값으로 되돌렸다")
            ts = self._stamp()

            # 판정 기준 변경 경고(관찰만). 세션이 이 필드를 적었어도 실행기 값으로 덮어쓴다.
            try:
                warnings = self._scan_criteria(step_base)
            except Exception as e:
                # 관찰용 검사다 — 어떤 예외도 빌드·재시도·실패 기록을 막지 않게 하고, 실패는 WARN 으로 남긴다.
                print(f"  WARN: 판정 기준 검사 실패 — {type(e).__name__}: {e}")
                warnings = []
            for s in index["steps"]:
                if s["step"] == step_num:
                    if warnings:
                        s["criteria_warnings"] = warnings
                    else:
                        s.pop("criteria_warnings", None)
            if warnings:
                print(f"  ⚠ 판정 기준 변경 {len(warnings)}건 — " + "; ".join(warnings))

            # 범위 밖 변경 경고(관찰만). 세션이 이 필드를 적었어도 실행기 값으로 덮어쓴다.
            self._record_scope_warnings(index, step_num, step_base, scope)

            # 권한 거부 내역(관찰만 — 판정은 바꾸지 않는다). 세션이 이 필드를 적었어도 실행기 값으로 덮어쓴다.
            denials = out.get("permissionDenials") or []
            for s in index["steps"]:
                if s["step"] == step_num:
                    if denials:
                        s["permission_denials"] = denials
                    else:
                        s.pop("permission_denials", None)
            if denials:
                print(f"  ⚠ 권한 거부 {len(denials)}건 — " + "; ".join(denials))

            build_err = None
            report_warnings = []
            if status == "completed":
                # 빌드가 통과하기 전에는 completed 를 남기지 않는다 — 빌드 중 실행기가 죽으면 다음 실행이 이 step 을 다시 돈다.
                for s in index["steps"]:
                    if s["step"] == step_num:
                        s["status"] = "pending"
                self._write_json(self._index_file, index)
                build_start = time.time_ns()  # Maven 리포트 기준 시각 — Maven 은 지워진 테스트의 옛 리포트를 남긴다.
                build_err = self._run_build()
                if build_err is None and marks:
                    # 리포트 대조 실패는 빌드 실패와 같은 길로 간다(요약 삭제·재시도·실패 기록). 경고는 판정을 바꾸지 않는다.
                    if not self._build_runs_tests:
                        print("  테스트 리포트 대조 건너뜀 — 빌드가 테스트를 돌리지 않는다")
                    else:
                        try:
                            build_err, report_warnings = self._check_reports(marks, step_start, build_start)
                        except Exception as e:
                            # 관찰용 검사와 같다 — 대조 코드가 고장 나서 step 을 막지 않게 WARN 으로 남기고 통과로 둔다.
                            print(f"  WARN: 테스트 리포트 확인 중 예외 — {type(e).__name__}: {e}")
                if build_err is None and self._check_cmd is not None:
                    # 검사 명령은 판정이다 — 위 try 밖에 두어 예외를 WARN 으로 삼키지 않는다. 실패는 빌드 실패와 같은 길.
                    build_err = self._run_check()
                if build_err is not None:
                    # 빌드가 통과하지 않은 세션의 요약은 다음 시도·다음 step 에 넘기지 않는다.
                    for s in index["steps"]:
                        if s["step"] == step_num:
                            s.pop("summary", None)

            if status == "completed" and build_err is None:
                # 빌드가 만든 범위 밖 변경도 커밋에 들어간다 — 커밋 전에 다시 본다.
                self._record_scope_warnings(index, step_num, step_base, scope, after_build=True)
                for s in index["steps"]:
                    if s["step"] == step_num:
                        s["status"] = "completed"
                        s["completed_at"] = ts
                        if report_warnings:
                            s["report_warnings"] = report_warnings
                self._write_json(self._index_file, index)
                if report_warnings:
                    print(f"  ⚠ 테스트 리포트 대조 경고 {len(report_warnings)}건 — " + "; ".join(report_warnings))
                self._commit_step(step_num, step_name)
                # 세션이 summary 에 적은 막다른 길·미확인을 완료 줄 바로 위에 올린다(관찰만 — 판정·상태는 그대로).
                summary = next((s.get("summary") or "" for s in index["steps"] if s["step"] == step_num), "")
                for mark in self._summary_marks(summary):
                    print(f"  ⚠ {mark}")
                print(f"  ✓ Step {step_num}: {step_name} [{elapsed}s]")
                return True

            if status == "blocked":
                for s in index["steps"]:
                    if s["step"] == step_num:
                        s["blocked_at"] = ts
                self._write_json(self._index_file, index)
                reason = next((s.get("blocked_reason", "") for s in index["steps"] if s["step"] == step_num), "")
                print(f"  ⏸ Step {step_num}: {step_name} blocked [{elapsed}s]")
                print(f"    Reason: {reason}")
                self._update_top_index("blocked")
                self._commit_state(step_num, f"{step_name} 중단 기록")
                sys.exit(2)

            err_msg = build_err or session_err or next(
                (s.get("error_message", "Step did not update status") for s in index["steps"] if s["step"] == step_num),
                "Step did not update status",
            )

            # 빌드 시간 초과는 코드보다 환경(JAVA_HOME·네트워크 등) 탓일 때가 많아 재시도해도 같다 — 그 자리에서 끝낸다. 검사 명령 시간 초과도 같다.
            # 세션 시간 초과도 같다 — 재시도하면 최악 MAX_RETRIES × SESSION_TIMEOUT 을 기다린다.
            # 세션 커밋도 재시도하지 않는다 — 커밋은 이미 이력에 있고, 재시도는 그 위에 쌓는다.
            timed_out = session_err is not None or (
                build_err is not None and build_err.startswith((self.BUILD_TIMEOUT_HEAD, self.CHECK_TIMEOUT_HEAD)))

            # 세션이 정상 종료(exit 0)하고 아무것도 바꾸지 않은 채 실패했으면 같은 지시로 다시 돌려도 같다 — 사람에게 넘긴다.
            # 빌드 실패는 재시도한다(빌드 오류가 다음 세션에 새로 전달된다). exit code 가 0 이 아니거나 없어도 재시도한다(일시 장애일 수 있다).
            no_change = (build_err is None and out.get("exitCode") == 0
                         and tree_before is not None and tree_before == tree_after)

            if attempt < self.MAX_RETRIES and not timed_out and not no_change:
                for s in index["steps"]:
                    if s["step"] == step_num:
                        s["status"] = "pending"
                        s.pop("error_message", None)
                self._write_json(self._index_file, index)
                prev_error = err_msg
                print(f"  ↻ Step {step_num}: retry {attempt}/{self.MAX_RETRIES} — {err_msg}")
            else:
                for s in index["steps"]:
                    if s["step"] == step_num:
                        s["status"] = "error"
                        if timed_out:
                            s["error_message"] = err_msg
                        elif no_change and attempt < self.MAX_RETRIES:
                            s["error_message"] = f"{self.NO_CHANGE_HEAD} {err_msg}"
                        else:
                            s["error_message"] = f"[{self.MAX_RETRIES}회 시도 후 실패] {err_msg}"
                        s["failed_at"] = ts
                self._write_json(self._index_file, index)
                self._update_top_index("error")
                # 빌드를 통과하지 않은 코드는 커밋하지 않는다 — 상태만 남기고 코드는 작업 트리에 둔다.
                self._commit_state(step_num, f"{step_name} 실패 기록")
                print(f"  ✗ Step {step_num}: {step_name} failed after {attempt} attempts [{elapsed}s]")
                print(f"    Error: {err_msg}")
                if no_change and not timed_out and attempt < self.MAX_RETRIES:
                    print(f"    세션이 phases/ 밖 파일을 바꾸지 않고 실패해 재시도하지 않았다 — "
                          f"step 파일을 고치거나 원인을 해결한 뒤 복구 절차로 다시 실행하라.")
                print(f"    빌드를 통과하지 않은 변경은 커밋하지 않고 작업 트리에 남겼다(git status).")
                sys.exit(1)

    def _execute_all_steps(self, guardrails: str):
        while True:
            index = self._read_json(self._index_file)
            self._check_index(index)
            # completed_at 은 빌드 통과 뒤 실행기만 쓴다. 없으면 검증 전에 실행기가 멈춘 step 이다 — 다시 돈다.
            unverified = [s for s in index["steps"] if s["status"] == "completed" and "completed_at" not in s]
            for s in unverified:
                s["status"] = "pending"
                s.pop("summary", None)
            if unverified:
                self._write_json(self._index_file, index)
            pending = next((s for s in index["steps"] if s["status"] == "pending"), None)
            if pending is None:
                print("\n  All steps completed!")
                return

            step_num = pending["step"]
            for s in index["steps"]:
                if s["step"] == step_num and "started_at" not in s:
                    s["started_at"] = self._stamp()
                    self._write_json(self._index_file, index)
                    break

            self._execute_single_step(pending, guardrails)

    def _finalize(self):
        index = self._read_json(self._index_file)
        index["completed_at"] = self._stamp()
        self._write_json(self._index_file, index)
        self._update_top_index("completed")

        msg = self._commit_msg("phase 완료")
        self._add_all(None, msg)
        if self._staged(None, msg):
            self._git_ok(self._run_git("commit", "-m", msg), "phase 완료 커밋", None, msg)
            print(f"  ✓ {msg}")

        if self._auto_push:
            branch = self._branch_name()
            r = self._run_git("push", "-u", "origin", branch)
            if r.returncode != 0:
                print(f"\n  ERROR: git push 실패: {r.stderr.strip()}")
                sys.exit(1)
            print(f"  ✓ Pushed to origin/{branch}")

        print(f"\n{'='*60}")
        print(f"  Phase '{self._phase_name}' completed!")
        print(f"{'='*60}")


def main():
    parser = argparse.ArgumentParser(description="Harness Step Executor")
    parser.add_argument("phase_dir", help="Phase directory name (e.g. 0-mvp)")
    parser.add_argument("--push", action="store_true", help="Push branch after completion")
    args = parser.parse_args()

    # 파일·파이프로 돌려도 줄마다 내보낸다 — 블록 버퍼링이면 빌드가 도는 동안 앞 줄이 로그에 나오지 않는다.
    if sys.stdout is not None:  # stdout 을 닫고 실행하면 None 이다 — 그때 print 는 아무것도 하지 않는다.
        sys.stdout.reconfigure(line_buffering=True)
    StepExecutor(args.phase_dir, auto_push=args.push).run()


if __name__ == "__main__":
    main()
