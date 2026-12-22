"""
execute.py 리팩터링 안전망 테스트.
리팩터링 전후 동작이 동일한지 검증한다.
"""

import contextlib
import json
import os
import subprocess
import sys
import textwrap
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import execute as ex


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def tmp_project(tmp_path):
    """phases/, CLAUDE.md, docs/ 를 갖춘 임시 프로젝트 구조."""
    phases_dir = tmp_path / "phases"
    phases_dir.mkdir()

    claude_md = tmp_path / "CLAUDE.md"
    claude_md.write_text("# Rules\n- rule one\n- rule two")

    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    (docs_dir / "arch.md").write_text("# Architecture\nSome content")
    (docs_dir / "guide.md").write_text("# Guide\nAnother doc")

    return tmp_path


@pytest.fixture
def phase_dir(tmp_project):
    """step 3개를 가진 phase 디렉토리."""
    d = tmp_project / "phases" / "ABC-1234"
    d.mkdir()

    index = {
        "project": "TestProject",
        "phase": "ABC-1234",
        "steps": [
            {"step": 0, "name": "setup", "status": "completed", "summary": "프로젝트 초기화 완료"},
            {"step": 1, "name": "core", "status": "completed", "summary": "핵심 로직 구현"},
            {"step": 2, "name": "ui", "status": "pending"},
        ],
    }
    (d / "index.json").write_text(json.dumps(index, indent=2, ensure_ascii=False))
    (d / "step2.md").write_text("# Step 2: UI\n\nUI를 구현하세요.")

    return d


@pytest.fixture
def top_index(tmp_project):
    """phases/index.json (top-level)."""
    top = {
        "phases": [
            {"dir": "ABC-1234", "status": "pending"},
            {"dir": "ABC-5678", "status": "pending"},
        ]
    }
    p = tmp_project / "phases" / "index.json"
    p.write_text(json.dumps(top, indent=2))
    return p


@pytest.fixture
def executor(tmp_project, phase_dir):
    """테스트용 StepExecutor 인스턴스. git 호출은 별도 mock 필요."""
    with patch.object(ex, "ROOT", tmp_project):
        inst = ex.StepExecutor("ABC-1234")
    # 내부 경로를 tmp_project 기준으로 재설정
    inst._root = str(tmp_project)
    inst._phases_dir = tmp_project / "phases"
    inst._phase_dir = phase_dir
    inst._phase_dir_name = "ABC-1234"
    inst._index_file = phase_dir / "index.json"
    inst._top_index_file = tmp_project / "phases" / "index.json"
    inst._build_cmd = "./gradlew build"  # run() 이 .claude/harness.json 에서 읽어 두는 값 — 머리말이 이 값을 보인다
    return inst


# ---------------------------------------------------------------------------
# _stamp (= 이전 now_iso)
# ---------------------------------------------------------------------------

class TestStamp:
    def test_returns_kst_timestamp(self, executor):
        result = executor._stamp()
        assert "+0900" in result

    def test_is_current_time(self, executor):
        before = datetime.now(ex.StepExecutor.TZ).replace(microsecond=0)
        result = executor._stamp()
        after = datetime.now(ex.StepExecutor.TZ).replace(microsecond=0) + timedelta(seconds=1)
        parsed = datetime.strptime(result, "%Y-%m-%dT%H:%M:%S%z")
        assert before <= parsed <= after


# ---------------------------------------------------------------------------
# _read_json / _write_json
# ---------------------------------------------------------------------------

class TestJsonHelpers:
    def test_roundtrip(self, tmp_path):
        data = {"key": "값", "nested": [1, 2, 3]}
        p = tmp_path / "test.json"
        ex.StepExecutor._write_json(p, data)
        loaded = ex.StepExecutor._read_json(p)
        assert loaded == data

    def test_save_ensures_ascii_false(self, tmp_path):
        p = tmp_path / "test.json"
        ex.StepExecutor._write_json(p, {"한글": "테스트"})
        raw = p.read_text()
        assert "한글" in raw
        assert "\\u" not in raw

    def test_save_indented(self, tmp_path):
        p = tmp_path / "test.json"
        ex.StepExecutor._write_json(p, {"a": 1})
        raw = p.read_text()
        assert "\n" in raw

    def test_load_nonexistent_raises(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            ex.StepExecutor._read_json(tmp_path / "nope.json")


# ---------------------------------------------------------------------------
# _load_guardrails
# ---------------------------------------------------------------------------

class TestLoadGuardrails:
    def test_loads_claude_md_and_docs(self, executor, tmp_project):
        with patch.object(ex, "ROOT", tmp_project):
            result = executor._load_guardrails()
        assert "# Rules" in result
        assert "rule one" in result
        assert "# Architecture" in result
        assert "# Guide" in result

    def test_sections_separated_by_divider(self, executor, tmp_project):
        with patch.object(ex, "ROOT", tmp_project):
            result = executor._load_guardrails()
        assert "---" in result

    def test_docs_sorted_alphabetically(self, executor, tmp_project):
        with patch.object(ex, "ROOT", tmp_project):
            result = executor._load_guardrails()
        arch_pos = result.index("arch")
        guide_pos = result.index("guide")
        assert arch_pos < guide_pos

    def test_no_claude_md(self, executor, tmp_project):
        (tmp_project / "CLAUDE.md").unlink()
        with patch.object(ex, "ROOT", tmp_project):
            result = executor._load_guardrails()
        assert "CLAUDE.md" not in result
        assert "Architecture" in result

    def test_no_docs_dir(self, executor, tmp_project):
        import shutil
        shutil.rmtree(tmp_project / "docs")
        with patch.object(ex, "ROOT", tmp_project):
            result = executor._load_guardrails()
        assert "Rules" in result
        assert "Architecture" not in result

    def test_empty_project(self, tmp_path):
        with patch.object(ex, "ROOT", tmp_path):
            # executor가 필요 없는 static-like 동작이므로 임시 인스턴스
            phases_dir = tmp_path / "phases" / "dummy"
            phases_dir.mkdir(parents=True)
            idx = {"project": "T", "phase": "t", "steps": []}
            (phases_dir / "index.json").write_text(json.dumps(idx))
            inst = ex.StepExecutor.__new__(ex.StepExecutor)
            result = inst._load_guardrails()
        assert result == ""

    # --- .claude/harness.json 원문 구획 ---

    SPEC_HEAD = "## 커맨드 (.claude/harness.json)"
    # 손으로 맞춘 공백·키 순서 — 다시 직렬화하면 달라진다. 끝 줄바꿈 둘은 떼어야 한다.
    SPEC_RAW = '{ "commands" : {"build":"./gradlew build",   "test": "./gradlew test"},\n  "build_status":"verified" }\n\n'

    def _write_spec(self, tmp_project):
        p = tmp_project / ".claude" / "harness.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(self.SPEC_RAW, encoding="utf-8")

    def _section(self):
        return f"{self.SPEC_HEAD}\n\n```json\n{self.SPEC_RAW.rstrip(chr(10))}\n```"

    def test_spec_section_once_between_claude_md_and_docs(self, executor, tmp_project):
        self._write_spec(tmp_project)
        with patch.object(ex, "ROOT", tmp_project):
            result = executor._load_guardrails()
        assert result.count(self.SPEC_HEAD) == 1, result
        assert result.count(self.SPEC_RAW.rstrip("\n")) == 1, result
        assert self._section() in result, result
        assert self._section() + "\n\n---\n\n## arch" in result, result
        assert result.index("## 프로젝트 규칙 (CLAUDE.md)") < result.index(self.SPEC_HEAD) < result.index("## arch")

    def test_spec_section_without_claude_md(self, executor, tmp_project):
        (tmp_project / "CLAUDE.md").unlink()
        self._write_spec(tmp_project)
        with patch.object(ex, "ROOT", tmp_project):
            result = executor._load_guardrails()
        assert result.startswith(self._section() + "\n\n---\n\n## arch"), result

    def test_no_spec_section_when_file_absent(self, executor, tmp_project):
        with patch.object(ex, "ROOT", tmp_project):
            result = executor._load_guardrails()
        assert "## 커맨드" not in result and "harness.json" not in result


# ---------------------------------------------------------------------------
# _build_step_context
# ---------------------------------------------------------------------------

class TestBuildStepContext:
    def test_includes_completed_with_summary(self, phase_dir):
        index = json.loads((phase_dir / "index.json").read_text())
        result = ex.StepExecutor._build_step_context(index)
        assert "Step 0 (setup): 프로젝트 초기화 완료" in result
        assert "Step 1 (core): 핵심 로직 구현" in result

    def test_excludes_pending(self, phase_dir):
        index = json.loads((phase_dir / "index.json").read_text())
        result = ex.StepExecutor._build_step_context(index)
        assert "ui" not in result

    def test_excludes_completed_without_summary(self, phase_dir):
        index = json.loads((phase_dir / "index.json").read_text())
        del index["steps"][0]["summary"]
        result = ex.StepExecutor._build_step_context(index)
        assert "setup" not in result
        assert "core" in result

    def test_empty_when_no_completed(self):
        index = {"steps": [{"step": 0, "name": "a", "status": "pending"}]}
        result = ex.StepExecutor._build_step_context(index)
        assert result == ""

    def test_has_header(self, phase_dir):
        index = json.loads((phase_dir / "index.json").read_text())
        result = ex.StepExecutor._build_step_context(index)
        assert result.startswith("## 이전 Step 산출물")


# ---------------------------------------------------------------------------
# _build_preamble
# ---------------------------------------------------------------------------

class TestBuildPreamble:
    def test_includes_project_name(self, executor):
        result = executor._build_preamble("", "")
        assert "TestProject" in result

    def test_includes_guardrails(self, executor):
        result = executor._build_preamble("GUARD_CONTENT", "")
        assert "GUARD_CONTENT" in result

    def test_includes_step_context(self, executor):
        ctx = "## 이전 Step 산출물\n\n- Step 0: done"
        result = executor._build_preamble("", ctx)
        assert "이전 Step 산출물" in result

    def test_no_commit_example(self, executor):
        # 세션은 커밋하지 않는다 — 커밋 예시를 주지 않는다.
        result = executor._build_preamble("", "")
        assert "[ABC-1234] step N" not in result

    def test_includes_rules(self, executor):
        result = executor._build_preamble("", "")
        assert "작업 규칙" in result
        assert "AC" in result

    def test_no_retry_section_by_default(self, executor):
        result = executor._build_preamble("", "")
        assert "이전 시도 실패" not in result

    def test_retry_section_with_prev_error(self, executor):
        result = executor._build_preamble("", "", prev_error="타입 에러 발생")
        assert "이전 시도 실패" in result
        assert "타입 에러 발생" in result

    def test_includes_max_retries(self, executor):
        result = executor._build_preamble("", "")
        assert str(ex.StepExecutor.MAX_RETRIES) in result

    def test_includes_index_path(self, executor):
        result = executor._build_preamble("", "")
        assert "/phases/ABC-1234/index.json" in result

    def test_names_step_template_fields(self, executor):
        # 양식의 칸 제목과 글자가 같아야 세션이 그 칸을 찾는다.
        result = executor._build_preamble("", "")
        assert "멈출 조건" in result
        assert "보여야 하는 것" in result

    def test_template_fields_are_conditional(self, executor):
        # 옛 양식 step(칸 없음)도 그대로 돌아야 한다 — 칸을 강제하지 않는다.
        lines = executor._build_preamble("", "").splitlines()
        for word in ("멈출 조건", "보여야 하는 것"):
            line = next(l for l in lines if word in l)
            assert "있으면" in line or "있고" in line, line

    def test_blocked_judged_before_completed(self, executor):
        result = executor._build_preamble("", "")
        assert result.index('→ "blocked"') < result.index('→ "completed"')

    def test_keeps_user_intervention_condition(self, executor):
        result = executor._build_preamble("", "")
        assert "사용자 개입" in result

    def test_retry_header_line(self, executor):
        result = executor._build_preamble("", "", prev_error="타입 에러 발생")
        assert "## ⚠ 이전 시도 실패 — 아래 에러를 보고 고친다" in result.splitlines()

    def test_no_banshi_in_preamble(self, executor):
        assert "반드시" not in executor._build_preamble("", "")
        assert "반드시" not in executor._build_preamble("", "", prev_error="타입 에러 발생")

    def _session_limit_line(self, pre):
        return next(l for l in pre.splitlines() if "세션 한도" in l)

    def test_session_limit_default(self, executor):
        assert "30분" in self._session_limit_line(executor._build_preamble("", ""))

    def test_session_limit_follows_session_timeout(self, executor):
        with patch.object(ex.StepExecutor, "SESSION_TIMEOUT", 600):
            line = self._session_limit_line(executor._build_preamble("", ""))
        assert "10분" in line

    def test_session_limit_before_guardrails(self, executor):
        pre = executor._build_preamble("GUARD_CONTENT", "")
        assert pre.index("세션 한도") < pre.index("GUARD_CONTENT")


# ---------------------------------------------------------------------------
# _update_top_index
# ---------------------------------------------------------------------------

class TestUpdateTopIndex:
    def test_completed(self, executor, top_index):
        executor._top_index_file = top_index
        executor._update_top_index("completed")
        data = json.loads(top_index.read_text())
        mvp = next(p for p in data["phases"] if p["dir"] == "ABC-1234")
        assert mvp["status"] == "completed"
        assert "completed_at" in mvp

    def test_error(self, executor, top_index):
        executor._top_index_file = top_index
        executor._update_top_index("error")
        data = json.loads(top_index.read_text())
        mvp = next(p for p in data["phases"] if p["dir"] == "ABC-1234")
        assert mvp["status"] == "error"
        assert "failed_at" in mvp

    def test_blocked(self, executor, top_index):
        executor._top_index_file = top_index
        executor._update_top_index("blocked")
        data = json.loads(top_index.read_text())
        mvp = next(p for p in data["phases"] if p["dir"] == "ABC-1234")
        assert mvp["status"] == "blocked"
        assert "blocked_at" in mvp

    def test_other_phases_unchanged(self, executor, top_index):
        executor._top_index_file = top_index
        executor._update_top_index("completed")
        data = json.loads(top_index.read_text())
        polish = next(p for p in data["phases"] if p["dir"] == "ABC-5678")
        assert polish["status"] == "pending"

    def test_nonexistent_dir_is_noop(self, executor, top_index):
        executor._top_index_file = top_index
        executor._phase_dir_name = "no-such-dir"
        original = json.loads(top_index.read_text())
        executor._update_top_index("completed")
        after = json.loads(top_index.read_text())
        for p_before, p_after in zip(original["phases"], after["phases"]):
            assert p_before["status"] == p_after["status"]

    def test_no_top_index_file(self, executor, tmp_path):
        executor._top_index_file = tmp_path / "nonexistent.json"
        executor._update_top_index("completed")  # should not raise


# ---------------------------------------------------------------------------
# _checkout_branch (mocked)
# ---------------------------------------------------------------------------

class TestCheckoutBranch:
    def _mock_git(self, executor, responses):
        call_idx = {"i": 0}
        calls = []
        def fake_git(*args):
            calls.append(args)
            idx = call_idx["i"]
            call_idx["i"] += 1
            if idx < len(responses):
                return responses[idx]
            return MagicMock(returncode=0, stdout="", stderr="")
        executor._run_git = fake_git
        return calls

    def test_already_on_branch(self, executor):
        self._mock_git(executor, [
            MagicMock(returncode=0, stdout="feature/ABC-1234\n", stderr=""),
        ])
        executor._checkout_branch()  # should return without checkout

    def test_branch_exists_checkout(self, executor):
        self._mock_git(executor, [
            MagicMock(returncode=0, stdout="main\n", stderr=""),
            MagicMock(returncode=0, stdout="", stderr=""),
            MagicMock(returncode=0, stdout="", stderr=""),
        ])
        executor._checkout_branch()

    def test_branch_not_exists_create(self, executor):
        calls = self._mock_git(executor, [
            MagicMock(returncode=0, stdout="main\n", stderr=""),
            MagicMock(returncode=1, stdout="", stderr="not found"),
            MagicMock(returncode=0, stdout="", stderr=""),
        ])
        assert executor._checkout_branch() is True  # 새 브랜치는 여기서 만들지 않는다 — 시작 전 검사 뒤에 만든다
        assert not any(c[0] == "checkout" for c in calls)
        executor._switch_branch(create=True)
        assert calls[-1] == ("checkout", "-b", "feature/ABC-1234")

    def test_checkout_fails_exits(self, executor, capsys):
        self._mock_git(executor, [
            MagicMock(returncode=0, stdout="main\n", stderr=""),
            MagicMock(returncode=1, stdout="", stderr=""),
            MagicMock(returncode=1, stdout="", stderr="dirty tree"),
        ])
        assert executor._checkout_branch() is True
        with pytest.raises(SystemExit) as exc_info:
            executor._switch_branch(create=True)
        assert exc_info.value.code == 1
        out = capsys.readouterr().out
        assert "ERROR: 브랜치 'feature/ABC-1234' checkout 실패." in out and "dirty tree" in out

    def test_no_git_exits(self, executor):
        self._mock_git(executor, [
            MagicMock(returncode=1, stdout="", stderr="not a git repo"),
        ])
        with pytest.raises(SystemExit) as exc_info:
            executor._checkout_branch()
        assert exc_info.value.code == 1


# ---------------------------------------------------------------------------
# _commit_step (mocked)
# ---------------------------------------------------------------------------

class TestCommitStep:
    def test_two_phase_commit(self, executor):
        calls = []
        def fake_git(*args):
            calls.append(args)
            if args[:2] == ("diff", "--cached"):
                return MagicMock(returncode=1)
            return MagicMock(returncode=0, stdout="", stderr="")
        executor._run_git = fake_git

        executor._commit_step(2, "ui")

        commit_calls = [c for c in calls if c[0] == "commit"]
        assert len(commit_calls) == 2
        assert commit_calls[0][2] == "[ABC-1234] step 2 ui"
        assert commit_calls[1][2] == "[ABC-1234] step 2 산출물 기록"

    def test_no_code_changes_skips_feat_commit(self, executor):
        call_count = {"diff": 0}
        calls = []
        def fake_git(*args):
            calls.append(args)
            if args[:2] == ("diff", "--cached"):
                call_count["diff"] += 1
                if call_count["diff"] == 1:
                    return MagicMock(returncode=0)
                return MagicMock(returncode=1)
            return MagicMock(returncode=0, stdout="", stderr="")
        executor._run_git = fake_git

        executor._commit_step(2, "ui")

        commit_msgs = [c[2] for c in calls if c[0] == "commit"]
        assert len(commit_msgs) == 1
        assert commit_msgs[0] == "[ABC-1234] step 2 산출물 기록"


# ---------------------------------------------------------------------------
# _invoke_claude (mocked)
# ---------------------------------------------------------------------------

def _fake_popen(stdout='{"permission_denials": []}', returncode=0):
    proc = MagicMock(returncode=returncode)
    proc.communicate.return_value = (stdout, "")
    return proc


class TestInvokeClaude:
    def test_invokes_claude_with_correct_args(self, executor):
        step = {"step": 2, "name": "ui"}
        preamble = "PREAMBLE\n"

        with patch("subprocess.Popen", return_value=_fake_popen('{"result": "ok"}')) as mock_popen:
            output = executor._invoke_claude(step, preamble, 1)

        cmd = mock_popen.call_args[0][0]
        assert cmd[0] == "claude"
        assert "-p" in cmd
        assert "--dangerously-skip-permissions" not in cmd
        assert "--output-format" in cmd
        assert "PREAMBLE" in cmd[-1]
        assert "UI를 구현하세요" in cmd[-1]

    def test_saves_output_json(self, executor):
        step = {"step": 2, "name": "ui"}

        with patch("subprocess.Popen", return_value=_fake_popen('{"ok": true}')):
            executor._invoke_claude(step, "preamble", 1)

        output_file = executor._phase_dir / "step2-output.json"
        assert output_file.exists()
        data = json.loads(output_file.read_text())
        assert data["step"] == 2
        assert data["name"] == "ui"
        assert data["exitCode"] == 0
        assert set(data) == {"step", "name", "exitCode", "timedOut", "stdout", "stderr", "permissionDenials", "usage"}

    def test_nonexistent_step_file_exits(self, executor):
        step = {"step": 99, "name": "nonexistent"}
        with pytest.raises(SystemExit) as exc_info:
            executor._invoke_claude(step, "preamble", 1)
        assert exc_info.value.code == 1

    def test_timeout_is_1800(self, executor):
        step = {"step": 2, "name": "ui"}
        proc = _fake_popen()

        with patch("subprocess.Popen", return_value=proc):
            executor._invoke_claude(step, "preamble", 1)

        assert proc.communicate.call_args[1]["timeout"] == 1800


# ---------------------------------------------------------------------------
# progress_indicator (= 이전 Spinner)
# ---------------------------------------------------------------------------

class TestProgressIndicator:
    def test_context_manager(self):
        import time
        with ex.progress_indicator("test") as pi:
            time.sleep(0.15)
        assert pi.elapsed >= 0.1

    def test_elapsed_increases(self):
        import time
        with ex.progress_indicator("test") as pi:
            time.sleep(0.2)
        assert pi.elapsed > 0

    def test_no_frames_when_stderr_is_not_a_terminal(self, monkeypatch):
        import io, time
        buf = io.StringIO()
        monkeypatch.setattr(sys, "stderr", buf)
        with ex.progress_indicator("test"):
            time.sleep(0.4)
        assert "\r" not in buf.getvalue()

    def test_frames_when_stderr_is_a_terminal(self, monkeypatch):
        import io, time

        class Tty(io.StringIO):
            def isatty(self):
                return True

        buf = Tty()
        monkeypatch.setattr(sys, "stderr", buf)
        with ex.progress_indicator("test"):
            assert _wait_until(lambda: buf.getvalue().count("\r") >= 2, 5)
        assert "test [" in buf.getvalue()  # 경과 초 값은 스레드 시작 시점에 따라 달라 보지 않는다

    def test_start_line_on_stdout_when_not_a_terminal(self, capsys):
        with ex.progress_indicator("Step 2/2 (2 done): ui"):
            pass
        out, err = capsys.readouterr()
        assert out == "  ▶ Step 2/2 (2 done): ui\n"
        assert err == ""

    def test_no_start_line_when_a_terminal(self, monkeypatch, capsys):
        import io

        class Tty(io.StringIO):
            def isatty(self):
                return True

        monkeypatch.setattr(sys, "stderr", Tty())
        with ex.progress_indicator("test"):
            pass
        assert capsys.readouterr().out == ""

    def test_start_line_each_attempt_with_retry_mark(self, executor, capsys):
        _session_does(executor, "completed", summary="UI 완료")
        executor._commit_step = MagicMock()
        executor._build_cmd = "test -f marker || { touch marker; exit 1; }"
        assert executor._execute_single_step({"step": 2, "name": "ui"}, "") is True
        starts = [l for l in capsys.readouterr().out.splitlines() if l.startswith("  ▶ ")]
        assert len(starts) == 2
        assert starts[0].endswith(": ui")
        assert starts[1].endswith(": ui [retry 2/3]")

    @staticmethod
    def _start_labels(executor, monkeypatch):
        """시작 줄 표기만 모은다 — 세션을 띄우기 전에 멈춘다."""
        labels = []

        @contextlib.contextmanager
        def fake(label):
            labels.append(label)
            raise KeyboardInterrupt  # 표기를 받은 뒤 멈춘다
            yield

        monkeypatch.setattr(ex, "progress_indicator", fake)
        return labels

    def test_start_label_counts_done_of_total(self, executor, monkeypatch):
        labels = self._start_labels(executor, monkeypatch)
        with pytest.raises(KeyboardInterrupt):
            executor._execute_single_step({"step": 2, "name": "ui"}, "")
        assert labels == ["Step 2 (2/3 done): ui"]

    def test_start_label_single_step_phase(self, executor, monkeypatch):
        idx = json.loads(executor._index_file.read_text())
        idx["steps"] = [{"step": 0, "name": "first", "status": "pending"}]
        executor._index_file.write_text(json.dumps(idx, ensure_ascii=False))
        (executor._phase_dir / "step0.md").write_text("# Step 0\n")  # executor._total 은 3 그대로 둔다
        labels = self._start_labels(executor, monkeypatch)
        with pytest.raises(KeyboardInterrupt):
            executor._execute_single_step({"step": 0, "name": "first"}, "")
        assert labels == ["Step 0 (0/1 done): first"]

    def test_start_label_total_from_index_not_cached_total(self, executor, monkeypatch):
        # 브랜치 전환 전 index 는 step 1개였고 전환 뒤 index 는 3개 중 2개 완료인 경우 — 분모도 지금 index 에서 센다.
        executor._total = 1
        labels = self._start_labels(executor, monkeypatch)
        with pytest.raises(KeyboardInterrupt):
            executor._execute_single_step({"step": 2, "name": "ui"}, "")
        assert labels == ["Step 2 (2/3 done): ui"]


class TestStepElapsedShown:
    """결과 줄의 소요 시간은 세션이 끝난 뒤 진행 표시기가 잰 값이다."""

    @pytest.fixture(autouse=True)
    def _indicator_measures_42s(self, monkeypatch):
        import contextlib, types

        @contextlib.contextmanager
        def fake(label):
            info = types.SimpleNamespace(elapsed=0.0)
            try:
                yield info
            finally:
                info.elapsed = 42.0  # 실제 표시기처럼 블록이 끝날 때 채운다

        monkeypatch.setattr(ex, "progress_indicator", fake)

    def test_completed_line(self, executor, capsys):
        _session_does(executor, "completed", summary="UI 완료")
        executor._commit_step = MagicMock()
        executor._build_cmd = "true"
        assert executor._execute_single_step({"step": 2, "name": "ui"}, "") is True
        assert "✓ Step 2: ui [42s]" in capsys.readouterr().out

    def test_blocked_line(self, executor, capsys):
        _session_does(executor, "blocked", blocked_reason="키 없음")
        executor._commit_state = MagicMock()
        assert _run_step(executor) == 2
        assert "⏸ Step 2: ui blocked [42s]" in capsys.readouterr().out

    def test_failed_line(self, executor, capsys):
        _session_does(executor, "completed", summary="UI 완료")
        executor._commit_state = MagicMock()
        executor._build_cmd = "exit 1"
        assert _run_step(executor) == 1
        assert f"failed after {ex.StepExecutor.MAX_RETRIES} attempts [42s]" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# main() CLI 파싱 (mocked)
# ---------------------------------------------------------------------------

class TestMainCli:
    def test_no_args_exits(self):
        with patch("sys.argv", ["execute.py"]):
            with pytest.raises(SystemExit) as exc_info:
                ex.main()
            assert exc_info.value.code == 2  # argparse exits with 2

    def test_invalid_phase_dir_exits(self):
        with patch("sys.argv", ["execute.py", "nonexistent"]):
            with patch.object(ex, "ROOT", Path("/tmp/fake_nonexistent")):
                with pytest.raises(SystemExit) as exc_info:
                    ex.main()
                assert exc_info.value.code == 1

    def test_missing_index_exits(self, tmp_project):
        (tmp_project / "phases" / "empty").mkdir()
        with patch("sys.argv", ["execute.py", "empty"]):
            with patch.object(ex, "ROOT", tmp_project):
                with pytest.raises(SystemExit) as exc_info:
                    ex.main()
                assert exc_info.value.code == 1


# ---------------------------------------------------------------------------
# _check_blockers (= 이전 main() error/blocked 체크)
# ---------------------------------------------------------------------------

class TestCheckBlockers:
    def _make_executor_with_steps(self, tmp_project, steps):
        d = tmp_project / "phases" / "test-phase"
        d.mkdir(exist_ok=True)
        index = {"project": "T", "phase": "test", "steps": steps}
        (d / "index.json").write_text(json.dumps(index))

        with patch.object(ex, "ROOT", tmp_project):
            inst = ex.StepExecutor.__new__(ex.StepExecutor)
        inst._root = str(tmp_project)
        inst._phases_dir = tmp_project / "phases"
        inst._phase_dir = d
        inst._phase_dir_name = "test-phase"
        inst._index_file = d / "index.json"
        inst._top_index_file = tmp_project / "phases" / "index.json"
        inst._phase_name = "test"
        inst._total = len(steps)
        return inst

    def test_error_step_exits_1(self, tmp_project):
        steps = [
            {"step": 0, "name": "ok", "status": "completed"},
            {"step": 1, "name": "bad", "status": "error", "error_message": "fail"},
        ]
        inst = self._make_executor_with_steps(tmp_project, steps)
        with pytest.raises(SystemExit) as exc_info:
            inst._check_blockers()
        assert exc_info.value.code == 1

    def test_blocked_step_exits_2(self, tmp_project):
        steps = [
            {"step": 0, "name": "ok", "status": "completed"},
            {"step": 1, "name": "stuck", "status": "blocked", "blocked_reason": "API key"},
        ]
        inst = self._make_executor_with_steps(tmp_project, steps)
        with pytest.raises(SystemExit) as exc_info:
            inst._check_blockers()
        assert exc_info.value.code == 2


# ---------------------------------------------------------------------------
# git 설정 (branch_prefix / commit_format)
# ---------------------------------------------------------------------------

class TestGitConfig:
    def _make(self, tmp_project, git_cfg=None):
        d = tmp_project / "phases" / "ABC-1234"
        if not d.exists():
            d.mkdir(parents=True)
        index = {"project": "T", "phase": "ABC-1234", "steps": []}
        if git_cfg is not None:
            index["git"] = git_cfg
        (d / "index.json").write_text(json.dumps(index, ensure_ascii=False))
        with patch.object(ex, "ROOT", tmp_project):
            return ex.StepExecutor("ABC-1234")

    def test_default_branch_name(self, tmp_project):
        inst = self._make(tmp_project)
        assert inst._branch_name() == "feature/ABC-1234"

    def test_default_commit_msg(self, tmp_project):
        inst = self._make(tmp_project)
        assert inst._commit_msg("주문 취소 추가") == "[ABC-1234] 주문 취소 추가"

    def test_custom_branch_prefix(self, tmp_project):
        inst = self._make(tmp_project, {"branch_prefix": "feat/"})
        assert inst._branch_name() == "feat/ABC-1234"

    def test_empty_branch_prefix(self, tmp_project):
        inst = self._make(tmp_project, {"branch_prefix": ""})
        assert inst._branch_name() == "ABC-1234"

    def test_custom_commit_format(self, tmp_project):
        inst = self._make(tmp_project, {"commit_format": "feat({ticket}): {message}"})
        assert inst._commit_msg("주문 취소 추가") == "feat(ABC-1234): 주문 취소 추가"

    def test_partial_git_block_falls_back(self, tmp_project):
        inst = self._make(tmp_project, {"branch_prefix": "hotfix/"})
        assert inst._branch_name() == "hotfix/ABC-1234"
        assert inst._commit_msg("수정") == "[ABC-1234] 수정"

    def test_invalid_commit_format_falls_back(self, tmp_project, capsys):
        inst = self._make(tmp_project, {"commit_format": "[{tickett}] {message}"})
        assert inst._commit_msg("수정") == "[ABC-1234] 수정"
        assert "WARN" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# AC 빌드 게이트 — .claude/harness.json 의 빌드 커맨드를 세션 뒤 직접 실행
# ---------------------------------------------------------------------------

import signal
import time


def _commands_md(block_lines):
    fence = "```"
    tail = fence + "\n\n## 다음 절\n"
    return "# Rules\n\n## 명령어\n\n> 설명\n\n" + fence + "\n" + "\n".join(block_lines) + "\n" + tail


FILLED = [
    "sh ./mvnw spring-boot:run      # 실행 — 미검증(DB 필요)",
    "sh ./mvnw verify               # 빌드 — 검증됨(BUILD SUCCESS)",
    "sh ./mvnw test                 # 테스트",
    "sh ./mvnw -q test-compile      # 컴파일 — 검증됨",
]


def _pid_alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _wait_until(cond, seconds=10.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if cond():
            return True
        time.sleep(0.05)
    return cond()


def _read_pid(path):
    try:
        return int(path.read_text())
    except (FileNotFoundError, ValueError):
        return None


def _kill_quietly(pid):
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


MISSING_SPEC_OUT = (
    "  ERROR: .claude/harness.json 이 없다 — 빌드 커맨드를 읽을 수 없다.\n"
    "  CLAUDE.md 의 `## 명령어` 블록은 더 읽지 않는다. /bootstrap 을 실행하거나 README 「커맨드 데이터 파일」 꼴로 직접 만들어 커밋하라.\n"
)


class TestLoadBuildCommand:
    """빌드 커맨드는 .claude/harness.json 에서만 읽는다. 파일이 없으면 CLAUDE.md 가 어떻든 두 줄을 찍고 멈춘다."""

    def _exits(self, executor, capsys):
        with pytest.raises(SystemExit) as e:
            executor._load_build_command()
        assert e.value.code == 1
        return capsys.readouterr().out

    def test_no_file_no_claude_md_exits(self, executor, tmp_project, capsys):
        (tmp_project / "CLAUDE.md").unlink()
        assert self._exits(executor, capsys) == MISSING_SPEC_OUT

    def test_no_file_filled_block_not_used(self, executor, tmp_project, capsys):
        (tmp_project / "CLAUDE.md").write_text(_commands_md(FILLED))
        assert self._exits(executor, capsys) == MISSING_SPEC_OUT
        assert executor._build_runs_tests is True and executor._check_cmd is None

    def test_directory_in_place_of_file_exits(self, executor, tmp_project, capsys):
        (tmp_project / ".claude" / "harness.json").mkdir(parents=True)
        out = self._exits(executor, capsys)  # IsADirectoryError 가 새어 나오면 SystemExit 가 아니라 실패한다
        lines = out.splitlines()
        assert len(lines) == 2, out
        assert lines[0].startswith("  ERROR: .claude/harness.json 빌드 커맨드를 쓸 수 없다 — 파일을 읽을 수 없다: "), out
        assert lines[1] == "  /bootstrap 을 먼저 실행하라."


class TestRunBuild:
    def test_pass_returns_none_and_runs(self, executor, tmp_project):
        executor._build_cmd = "touch built-marker"
        assert executor._run_build() is None
        assert (tmp_project / "built-marker").exists()

    def test_fail_returns_exit_code_and_tail(self, executor):
        executor._build_cmd = "for i in $(seq 1 100); do echo line$i; done; exit 3"
        err = executor._run_build()
        assert "exit 3" in err
        assert "line100" in err
        assert "line1\n" not in err

    def test_runs_in_project_root(self, executor, tmp_project):
        (tmp_project / "root-marker-p5").write_text("")
        executor._build_cmd = "test -f root-marker-p5"
        assert executor._run_build() is None

    def test_comment_and_quoted_hash_go_to_shell(self, executor, tmp_project):
        executor._build_cmd = "printf '%s\\n' \"a #b\" > quoted.out   # 빌드 — 주석은 셸이 버린다; exit 1"
        assert executor._run_build() is None
        assert (tmp_project / "quoted.out").read_text() == "a #b\n"

    def test_undecodable_output_does_not_crash(self, executor):
        executor._build_cmd = "printf '\\377\\376 broken'; exit 2"
        err = executor._run_build()
        assert "exit 2" in err

    def test_timeout_kills_child_processes(self, executor, tmp_project):
        executor._build_cmd = "sleep 20 & echo $! > child.pid; wait"
        pid = None
        try:
            with patch.object(ex.StepExecutor, "BUILD_TIMEOUT", 3):
                err = executor._run_build()
            pid = int((tmp_project / "child.pid").read_text())
            assert "시간 초과" in err
            assert _wait_until(lambda: not _pid_alive(pid)), f"자식 {pid} 가 남았다"
        finally:
            pid = pid or _read_pid(tmp_project / "child.pid")
            if pid:
                _kill_quietly(pid)

    def test_drain_after_timeout_is_bounded(self, executor, tmp_project):
        # 그룹 밖(새 세션)으로 나간 손자가 출력 파이프를 쥐고 있어도 정리 단계가 끝없이 기다리지 않는다.
        executor._build_cmd = (
            f"{sys.executable} -c \"import os,time; os.setsid(); "
            f"open('escaped.pid','w').write(str(os.getpid())); time.sleep(15)\" & wait"
        )
        pid = None
        try:
            t0 = time.monotonic()
            with patch.object(ex.StepExecutor, "BUILD_TIMEOUT", 3), \
                 patch.object(ex.StepExecutor, "DRAIN_TIMEOUT", 0.5):
                err = executor._run_build()
            elapsed = time.monotonic() - t0
            pid = int((tmp_project / "escaped.pid").read_text())
            assert elapsed < 10, f"{elapsed:.1f}초 걸렸다"
            assert "시간 초과" in err
            assert "출력 회수" in err
        finally:
            pid = pid or _read_pid(tmp_project / "escaped.pid")
            if pid:
                _kill_quietly(pid)

    def test_interrupt_kills_child_processes(self, tmp_path):
        code = (
            "import sys; sys.path.insert(0, sys.argv[1]); import execute as ex\n"
            "e = ex.StepExecutor.__new__(ex.StepExecutor)\n"
            "e._root = sys.argv[2]; e._build_cmd = 'sleep 20 & echo $! > child.pid; wait'\n"
            "e._run_build()\n"
        )
        p = subprocess.Popen(
            [sys.executable, "-c", code, str(Path(ex.__file__).parent), str(tmp_path)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        pid_file = tmp_path / "child.pid"
        pid = None
        try:
            assert _wait_until(lambda: pid_file.exists() and pid_file.read_text().strip()), "빌드가 시작되지 않았다"
            pid = int(pid_file.read_text())
            p.send_signal(signal.SIGINT)
            p.wait(timeout=10)
            assert _wait_until(lambda: not _pid_alive(pid)), f"자식 {pid} 가 남았다"
        finally:
            if p.poll() is None:
                p.kill()
                p.wait()
            pid = pid or _read_pid(pid_file)
            if pid:
                _kill_quietly(pid)


class TestRunOrder:
    def test_build_command_read_after_checkout(self, executor):
        order = []
        for name in ["_print_header", "_check_clean_tree", "_check_blockers", "_checkout_branch",
                     "_load_guardrails", "_ensure_created_at", "_execute_all_steps", "_finalize"]:
            setattr(executor, name, (lambda n: lambda *a, **k: order.append(n))(name))
        executor._load_build_command = lambda: order.append("_load_build_command") or "true"
        executor.run()
        assert order.index("_load_build_command") > order.index("_checkout_branch")
        # 트리 검사는 checkout 전(부작용 없이 멈춤), 차단 판정은 checkout 뒤(전환된 브랜치의 index).
        assert order.index("_check_clean_tree") < order.index("_checkout_branch") < order.index("_check_blockers")


class TestExecuteSingleStepBuildGate:
    """세션이 completed 를 적어도 빌드가 통과하기 전에는 completed 로 남기지 않는다."""

    def _session_writes(self, executor, status, **extra):
        calls = []

        def fake_invoke(step, preamble, attempt):
            calls.append(preamble)
            idx = json.loads(executor._index_file.read_text())
            for s in idx["steps"]:
                if s["step"] == step["step"]:
                    s["status"] = status
                    s.update(extra)
            executor._index_file.write_text(json.dumps(idx, ensure_ascii=False))
            return {}

        executor._invoke_claude = fake_invoke
        executor._commit_step = MagicMock()
        executor._commit_state = MagicMock()
        return calls

    def _step2(self, executor):
        idx = json.loads(executor._index_file.read_text())
        return next(s for s in idx["steps"] if s["step"] == 2)

    def test_build_passes_completes(self, executor, tmp_project):
        calls = self._session_writes(executor, "completed", summary="UI 완료")
        executor._build_cmd = "touch built-marker"
        assert executor._execute_single_step(self._step2(executor), "") is True
        assert len(calls) == 1
        assert (tmp_project / "built-marker").exists()
        assert self._step2(executor)["status"] == "completed"
        assert "completed_at" in self._step2(executor)
        executor._commit_step.assert_called_once()

    def test_build_fail_then_pass_retries_with_build_error(self, executor, tmp_project):
        calls = self._session_writes(executor, "completed", summary="UI 완료")
        executor._build_cmd = "test -f marker || { touch marker; echo BUILD-BOOM; exit 1; }"
        assert executor._execute_single_step(self._step2(executor), "") is True
        assert len(calls) == 2
        assert "BUILD-BOOM" in calls[1]
        executor._commit_step.assert_called_once()

    def test_build_fails_every_attempt_marks_error(self, executor):
        calls = self._session_writes(executor, "completed", summary="UI 완료")
        executor._build_cmd = "echo BUILD-BOOM; exit 1"
        with pytest.raises(SystemExit) as e:
            executor._execute_single_step(self._step2(executor), "")
        assert e.value.code == 1
        assert len(calls) == ex.StepExecutor.MAX_RETRIES
        s = self._step2(executor)
        assert s["status"] == "error"
        assert "BUILD-BOOM" in s["error_message"]
        assert f"[{ex.StepExecutor.MAX_RETRIES}회 시도 후 실패]" in s["error_message"]
        assert "summary" not in s
        assert executor._commit_step.call_count == 0
        assert executor._commit_state.call_count == 1

    def test_blocked_does_not_run_build(self, executor, tmp_project):
        self._session_writes(executor, "blocked", blocked_reason="API 키")
        executor._build_cmd = "touch build-ran"
        with pytest.raises(SystemExit) as e:
            executor._execute_single_step(self._step2(executor), "")
        assert e.value.code == 2
        assert not (tmp_project / "build-ran").exists()

    def test_session_error_does_not_run_build(self, executor, tmp_project):
        self._session_writes(executor, "error", error_message="컴파일 실패")
        executor._build_cmd = "touch build-ran"
        with pytest.raises(SystemExit):
            executor._execute_single_step(self._step2(executor), "")
        assert not (tmp_project / "build-ran").exists()

    @pytest.mark.parametrize("exc", [KeyboardInterrupt, OSError])
    def test_crash_during_build_leaves_no_completed(self, executor, exc):
        self._session_writes(executor, "completed", summary="UI 완료")
        executor._build_cmd = "true"

        def boom():
            raise exc("빌드 중 중단")

        executor._run_build = boom
        with pytest.raises(exc):
            executor._execute_single_step(self._step2(executor), "")
        assert self._step2(executor)["status"] == "pending"
        executor._commit_step.assert_not_called()

    def test_build_timeout_ends_step_without_retry(self, executor):
        calls = self._session_writes(executor, "completed", summary="UI 완료")
        executor._build_cmd = "sleep 20"
        with patch.object(ex.StepExecutor, "BUILD_TIMEOUT", 1):
            with pytest.raises(SystemExit) as e:
                executor._execute_single_step(self._step2(executor), "")
        assert e.value.code == 1
        assert len(calls) == 1
        s = self._step2(executor)
        assert s["status"] == "error"
        assert s["error_message"].startswith("AC 빌드 시간 초과(1초)")
        assert "summary" not in s
        assert executor._commit_step.call_count == 0
        assert executor._commit_state.call_count == 1

    def test_build_timeout_with_cut_marker_ends_step_without_retry(self, executor):
        # 시간 초과로 회수한 출력이 40줄을 넘어 잘림 표시가 붙어도 재시도하지 않는다.
        calls = self._session_writes(executor, "completed", summary="UI 완료")
        executor._build_cmd = "for i in $(seq 1 50); do echo line$i; done; sleep 20"
        with patch.object(ex.StepExecutor, "BUILD_TIMEOUT", 1):
            with pytest.raises(SystemExit) as e:
                executor._execute_single_step(self._step2(executor), "")
        assert e.value.code == 1
        assert len(calls) == 1
        s = self._step2(executor)
        assert s["status"] == "error"
        assert s["error_message"].startswith("AC 빌드 시간 초과(1초)")
        assert "(출력 50줄 중 마지막 40줄)\nline11\n" in s["error_message"]

    def test_build_failure_clears_summary_before_retry(self, executor):
        seen = []
        calls = self._session_writes(executor, "completed", summary="UI 완료")
        inner = executor._invoke_claude

        def recording_invoke(step, preamble, attempt):
            seen.append(self._step2(executor).get("summary"))
            return inner(step, preamble, attempt)

        executor._invoke_claude = recording_invoke
        executor._build_cmd = "test -f marker || { touch marker; exit 1; }"
        assert executor._execute_single_step(self._step2(executor), "") is True
        assert seen == [None, None]


class TestUnverifiedCompleted:
    """completed_at 은 빌드 통과 뒤 실행기만 쓴다 — 없으면 검증되지 않은 completed 다."""

    def test_completed_without_completed_at_runs_again(self, executor):
        idx = json.loads(executor._index_file.read_text())
        idx["steps"][0]["completed_at"] = "2026-11-26T09:00:00+0900"
        idx["steps"][1]["status"] = "completed"
        idx["steps"][1].pop("completed_at", None)
        executor._index_file.write_text(json.dumps(idx, ensure_ascii=False))
        ran = []

        def fake_single(step, guardrails):
            cur = json.loads(executor._index_file.read_text())
            s = next(x for x in cur["steps"] if x["step"] == step["step"])
            ran.append((step["step"], s["status"], s.get("summary")))
            s["status"] = "completed"
            s["completed_at"] = "2026-11-26T10:00:00+0900"
            executor._index_file.write_text(json.dumps(cur, ensure_ascii=False))
            return True

        executor._execute_single_step = fake_single
        executor._execute_all_steps("")
        assert [r[0] for r in ran] == [1, 2]
        assert ran[0][1] == "pending" and ran[0][2] is None


# ---------------------------------------------------------------------------
# 실패 경로 — 미검증 코드 커밋, 작업 트리 확인, 세션 시간 초과, 차단 판정
# ---------------------------------------------------------------------------

SUCCESS_MSG = "[ABC-1234] step 2 ui"


def _git_init(tmp_project, monkeypatch, *add_paths):
    """사용자 git 설정과 분리된 실제 저장소. add_paths 를 첫 커밋에 넣는다."""
    for k, v in {
        "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
    }.items():
        monkeypatch.setenv(k, v)

    def g(*args):
        return subprocess.run(["git", *args], cwd=tmp_project, capture_output=True,
                              text=True, check=True).stdout

    g("init", "-q", "-b", "main")
    g("add", "--", *add_paths)
    g("commit", "-q", "-m", "init")
    return g


@pytest.fixture
def git_repo(tmp_project, phase_dir, monkeypatch):
    """픽스처 파일 전부를 첫 커밋에 넣은 실제 저장소."""
    return _git_init(tmp_project, monkeypatch, ".")


def _session_does(executor, status, write=None, stage=False, **extra):
    """세션 흉내: 코드 파일을 쓰고(선택, staged 까지) index 의 step 2 status 를 적는다."""
    calls = []

    def fake_invoke(step, preamble, attempt):
        calls.append(preamble)
        root = Path(executor._root)
        if write:
            p = root / write
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(f"attempt {len(calls)}\n")
            if stage:
                subprocess.run(["git", "add", write], cwd=root, check=True)
        idx = json.loads(executor._index_file.read_text())
        for s in idx["steps"]:
            if s["step"] == step["step"]:
                s["status"] = status
                s.update(extra)
        executor._index_file.write_text(json.dumps(idx, ensure_ascii=False))
        return {}

    executor._invoke_claude = fake_invoke
    return calls


def _committed_files(g):
    return set(filter(None, g("log", "--name-only", "--format=").splitlines()))


def _head_step2(g):
    idx = json.loads(g("show", "HEAD:phases/ABC-1234/index.json"))
    return next(s for s in idx["steps"] if s["step"] == 2)


class TestFailureDoesNotCommitUnverifiedCode:
    """빌드가 통과하지 않은 코드는 성공 메시지 커밋에 들어가지 않는다."""

    def _fail(self, executor):
        executor._build_cmd = "exit 1"
        with pytest.raises(SystemExit) as e:
            executor._execute_single_step({"step": 2, "name": "ui"}, "")
        return e.value.code

    def test_final_failure_has_no_success_commit(self, executor, git_repo):
        _session_does(executor, "completed", write="src/Ui.java", summary="UI")
        assert self._fail(executor) == 1
        assert SUCCESS_MSG not in git_repo("log", "--format=%s").splitlines()

    def test_final_failure_leaves_code_uncommitted_and_commits_state(self, executor, git_repo):
        _session_does(executor, "completed", write="src/Ui.java", summary="UI")
        assert self._fail(executor) == 1
        assert "src/Ui.java" not in _committed_files(git_repo)
        assert (Path(executor._root) / "src/Ui.java").exists()
        assert _head_step2(git_repo)["status"] == "error"
        assert git_repo("log", "-1", "--format=%s").strip() == f"{SUCCESS_MSG} 실패 기록"

    def test_staged_code_stays_out_of_state_commit(self, executor, git_repo):
        _session_does(executor, "completed", write="src/Ui.java", stage=True, summary="UI")
        assert self._fail(executor) == 1
        assert "src/Ui.java" not in _committed_files(git_repo)
        assert _head_step2(git_repo)["status"] == "error"
        assert "src/Ui.java" in git_repo("diff", "--cached", "--name-only")

    def test_blocked_commits_state_only(self, executor, git_repo):
        _session_does(executor, "blocked", write="src/Ui.java", blocked_reason="API 키")
        executor._build_cmd = "true"
        with pytest.raises(SystemExit) as e:
            executor._execute_single_step({"step": 2, "name": "ui"}, "")
        assert e.value.code == 2
        assert "src/Ui.java" not in _committed_files(git_repo)
        assert _head_step2(git_repo)["status"] == "blocked"
        assert git_repo("log", "-1", "--format=%s").strip() == f"{SUCCESS_MSG} 중단 기록"

    def test_success_still_commits_code_with_step_message(self, executor, git_repo):
        _session_does(executor, "completed", write="src/Ui.java", summary="UI")
        executor._build_cmd = "true"
        assert executor._execute_single_step({"step": 2, "name": "ui"}, "") is True
        assert SUCCESS_MSG in git_repo("log", "--format=%s").splitlines()
        assert git_repo("status", "--porcelain") == ""

    def test_preamble_tells_session_not_to_commit(self, executor):
        p = executor._build_preamble("", "")
        assert "모든 변경사항을 커밋하라" not in p
        assert "커밋하지 마라" in p


class TestCleanTreeBeforeRun:
    """phases/ 밖에 커밋되지 않은 변경이 있으면 실행 전에 목록을 보이고 멈춘다."""

    STEPS = ["_print_header", "_check_blockers", "_checkout_branch", "_load_guardrails",
             "_ensure_created_at", "_execute_all_steps", "_finalize"]

    def _run(self, executor):
        order = []
        for name in self.STEPS:
            setattr(executor, name, (lambda n: lambda *a, **k: order.append(n))(name))
        executor._load_build_command = lambda: order.append("_load_build_command") or "true"
        code = None
        try:
            executor.run()
        except SystemExit as e:
            code = e.code
        return code, order

    def _stops(self, executor, capsys, *paths):
        code, order = self._run(executor)
        out = capsys.readouterr().out
        assert code == 1
        assert "_checkout_branch" not in order
        for p in paths:
            assert p in out
        return out

    def test_clean_tree_runs(self, executor, git_repo):
        code, order = self._run(executor)
        assert code is None and "_execute_all_steps" in order

    def test_modified_file_outside_phases_stops(self, executor, git_repo, capsys):
        (Path(executor._root) / "CLAUDE.md").write_text("changed")
        self._stops(executor, capsys, "CLAUDE.md")

    def test_staged_file_outside_phases_stops(self, executor, git_repo, capsys):
        (Path(executor._root) / "docs/arch.md").write_text("changed")
        git_repo("add", "docs/arch.md")
        self._stops(executor, capsys, "docs/arch.md")

    def test_untracked_file_in_new_dir_listed_by_path(self, executor, git_repo, capsys):
        p = Path(executor._root) / "src/main/New.java"
        p.parent.mkdir(parents=True)
        p.write_text("x")
        self._stops(executor, capsys, "src/main/New.java")

    def test_path_with_space_and_hangul_is_shown_unquoted(self, executor, git_repo, capsys):
        (Path(executor._root) / "docs/새 문서.md").write_text("x")
        self._stops(executor, capsys, "docs/새 문서.md")

    def test_rename_out_of_phases_stops(self, executor, git_repo, capsys):
        git_repo("mv", "phases/ABC-1234/step2.md", "moved.md")
        self._stops(executor, capsys, "moved.md")

    def test_rename_into_phases_stops_on_old_path(self, executor, git_repo, capsys):
        # rename 쌍을 한 항목으로 읽으면 원래 경로(phases/ 밖)가 깨져 보이거나 빠진다.
        git_repo("mv", "docs/arch.md", "phases/ABC-1234/arch.md")
        self._stops(executor, capsys, "docs/arch.md")

    def test_changes_inside_phases_only_run(self, executor, git_repo):
        (Path(executor._root) / "phases/ABC-1234/step3.md").write_text("new step")
        (Path(executor._root) / "phases/ABC-1234/step2.md").write_text("edited")
        code, order = self._run(executor)
        assert code is None and "_execute_all_steps" in order

    def test_not_a_git_repo_stops(self, executor, capsys):
        code, order = self._run(executor)
        assert code == 1
        assert "_checkout_branch" not in order


def _fake_claude(bin_dir, pid_file, calls_file, index_file):
    """index 에 completed 를 적고, 자식 하나를 띄운 뒤 매달리는 가짜 claude."""
    bin_dir.mkdir(exist_ok=True)
    script = bin_dir / "claude"
    script.write_text(textwrap.dedent(f"""\
        #!{sys.executable}
        import json, subprocess, time
        open({str(calls_file)!r}, "a").write("x")
        p = {str(index_file)!r}
        idx = json.load(open(p))
        for s in idx["steps"]:
            if s["step"] == 2:
                s["status"] = "completed"; s["summary"] = "UI"
        json.dump(idx, open(p, "w"))
        child = subprocess.Popen(["sleep", "300"])
        open({str(pid_file)!r}, "w").write(str(child.pid))
        time.sleep(300)
        """))
    script.chmod(0o755)


class TestSessionTimeout:
    """세션 시간 초과는 traceback 없이, 재시도 없이 error 로 끝나고, 세션이 띄운 프로세스도 끝낸다."""

    def test_session_timeout_ends_step_as_error(self, executor, tmp_project, monkeypatch):
        bin_dir, pid_file, calls_file = tmp_project / "bin", tmp_project / "child.pid", tmp_project / "calls"
        _fake_claude(bin_dir, pid_file, calls_file, executor._index_file)
        monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
        executor._commit_state = MagicMock()
        executor._commit_step = MagicMock()
        executor._build_cmd = "touch build-ran"
        real_run = subprocess.run

        def short_run(*a, **k):  # 4b9a22f 는 subprocess.run(timeout=1800) — 시험에서는 1초로 줄인다.
            if "timeout" in k:
                k["timeout"] = 1
            return real_run(*a, **k)

        try:
            with patch("subprocess.run", short_run), \
                 patch.object(ex.StepExecutor, "SESSION_TIMEOUT", 1, create=True):
                with pytest.raises(SystemExit) as e:
                    executor._execute_single_step({"step": 2, "name": "ui"}, "")
            assert e.value.code == 1
            assert calls_file.read_text() == "x"
            assert not (tmp_project / "build-ran").exists()
            s = json.loads(executor._index_file.read_text())["steps"][2]
            assert s["status"] == "error"
            assert s["error_message"].startswith("세션 시간 초과(1초)")
            assert "summary" not in s
            executor._commit_state.assert_called_once()
            executor._commit_step.assert_not_called()
            child = _read_pid(pid_file)
            assert child is not None
            assert _wait_until(lambda: not _pid_alive(child), 5), "세션이 띄운 자식이 남았다"
        finally:
            pid = _read_pid(pid_file)
            if pid:
                _kill_quietly(pid)


class TestCheckBlockersAllSteps:
    """뒤쪽 step 이 completed 여도 앞쪽 error·blocked 를 본다."""

    def _make(self, tmp_project, steps):
        return TestCheckBlockers()._make_executor_with_steps(tmp_project, steps)

    def test_error_before_completed_exits_1(self, tmp_project):
        inst = self._make(tmp_project, [
            {"step": 0, "name": "a", "status": "error", "error_message": "x"},
            {"step": 1, "name": "b", "status": "completed"},
        ])
        with pytest.raises(SystemExit) as e:
            inst._check_blockers()
        assert e.value.code == 1

    def test_blocked_before_completed_exits_2(self, tmp_project):
        inst = self._make(tmp_project, [
            {"step": 0, "name": "a", "status": "blocked", "blocked_reason": "x"},
            {"step": 1, "name": "b", "status": "completed"},
            {"step": 2, "name": "c", "status": "pending"},
        ])
        with pytest.raises(SystemExit) as e:
            inst._check_blockers()
        assert e.value.code == 2

    def test_first_problem_in_step_order_wins(self, tmp_project):
        # 뒤에서부터 보면 step 1 의 error(exit 1)가 먼저 걸린다.
        inst = self._make(tmp_project, [
            {"step": 0, "name": "a", "status": "blocked", "blocked_reason": "x"},
            {"step": 1, "name": "b", "status": "error", "error_message": "y"},
        ])
        with pytest.raises(SystemExit) as e:
            inst._check_blockers()
        assert e.value.code == 2

    def test_error_on_switched_branch_is_seen(self, executor, git_repo, tmp_project, capsys):
        """main 에서 띄웠는데 feature 브랜치 index 에 error 가 있으면 step 을 돌리지 않고 멈춘다."""
        idx = json.loads(executor._index_file.read_text())
        for s in idx["steps"][:2]:
            s["completed_at"] = "2026-11-26T09:00:00+0900"  # 검증된 completed (재실행 대상 아님)
        executor._index_file.write_text(json.dumps(idx, ensure_ascii=False))
        git_repo("commit", "-q", "-am", "step 0·1 완료")
        git_repo("checkout", "-q", "-b", "feature/ABC-1234")
        idx = json.loads(executor._index_file.read_text())
        idx["steps"][2].update(status="error", error_message="빌드 실패")
        executor._index_file.write_text(json.dumps(idx, ensure_ascii=False))
        git_repo("commit", "-q", "-am", "step 2 실패 기록")
        git_repo("checkout", "-q", "main")

        executor._load_build_command = lambda: "true"
        executor._load_guardrails = lambda: ""
        executor._invoke_claude = MagicMock()
        with pytest.raises(SystemExit) as e:
            executor.run()
        assert e.value.code == 1
        executor._invoke_claude.assert_not_called()
        assert "completed_at" not in json.loads(executor._index_file.read_text())
        # checkout 실패로 멈춘 것이 아니라, 전환된 브랜치의 index 를 보고 멈췄다.
        assert git_repo("rev-parse", "--abbrev-ref", "HEAD").strip() == "feature/ABC-1234"
        assert "빌드 실패" in capsys.readouterr().out


class TestStateCommitWithIgnoredOutput:
    """상태 커밋은 무시 규칙(phases/**/step*-output.json)이 있어도·없어도, phases/ 가 미추적이어도 남는다."""

    IGNORE = "phases/**/step*-output.json\n"

    def _repo(self, tmp_project, monkeypatch, ignore):
        if ignore:
            (tmp_project / ".gitignore").write_text(self.IGNORE)
        paths = ["CLAUDE.md", "docs"] + ([".gitignore"] if ignore else [])
        return _git_init(tmp_project, monkeypatch, *paths)  # phases/ 는 한 번도 커밋하지 않는다

    def _session(self, executor, status, **extra):
        inner = _session_does(executor, status, write="src/Ui.java", **extra)
        fake = executor._invoke_claude

        def with_output(step, preamble, attempt):
            (executor._phase_dir / f"step{step['step']}-output.json").write_text("{}")
            return fake(step, preamble, attempt)

        executor._invoke_claude = with_output
        return inner

    def _check(self, g, tmp_project, status, title):
        assert g("log", "-1", "--format=%s").strip() == f"{SUCCESS_MSG} {title}"
        idx = json.loads(g("show", "HEAD:phases/ABC-1234/index.json"))
        assert idx["steps"][2]["status"] == status
        top = json.loads(g("show", "HEAD:phases/index.json"))
        assert next(p for p in top["phases"] if p["dir"] == "ABC-1234")["status"] == status
        committed = _committed_files(g)
        for f in ("src/Ui.java", "phases/ABC-1234/step2.md", "phases/ABC-1234/step2-output.json"):
            assert f not in committed
        assert (tmp_project / "src/Ui.java").exists()
        assert (tmp_project / "phases/ABC-1234/step2.md").exists()

    @pytest.mark.parametrize("ignore", [True, False], ids=["ignore-rule", "no-ignore-rule"])
    def test_final_failure_commits_both_indexes(self, executor, tmp_project, top_index, monkeypatch, ignore):
        g = self._repo(tmp_project, monkeypatch, ignore)
        self._session(executor, "completed", summary="UI")
        executor._build_cmd = "exit 1"
        with pytest.raises(SystemExit) as e:
            executor._execute_single_step({"step": 2, "name": "ui"}, "")
        assert e.value.code == 1
        self._check(g, tmp_project, "error", "실패 기록")

    def test_blocked_commits_both_indexes(self, executor, tmp_project, top_index, monkeypatch):
        g = self._repo(tmp_project, monkeypatch, True)
        self._session(executor, "blocked", blocked_reason="API 키")
        executor._build_cmd = "true"
        with pytest.raises(SystemExit) as e:
            executor._execute_single_step({"step": 2, "name": "ui"}, "")
        assert e.value.code == 2
        self._check(g, tmp_project, "blocked", "중단 기록")


class TestSessionTimeoutTruncatedIndex:
    """세션이 index.json 을 쓰다 시간 초과로 끝나도 실행기는 죽지 않고 error 를 기록한다."""

    def test_truncated_index_after_timeout_records_error(self, executor):
        def truncating_invoke(step, preamble, attempt):
            text = executor._index_file.read_text()
            executor._index_file.write_text(text[: len(text) // 2])
            return {"timedOut": True}

        executor._invoke_claude = truncating_invoke
        executor._commit_state = MagicMock()
        executor._commit_step = MagicMock()
        executor._build_cmd = "true"
        with pytest.raises(SystemExit) as e:
            executor._execute_single_step({"step": 2, "name": "ui"}, "")
        assert e.value.code == 1
        s = json.loads(executor._index_file.read_text())["steps"][2]
        assert s["status"] == "error"
        assert s["error_message"].startswith("세션 시간 초과")
        executor._commit_state.assert_called_once()
        executor._commit_step.assert_not_called()


# ---------------------------------------------------------------------------
# 세션 커밋 감지, 판정 기준 변경 경고
# ---------------------------------------------------------------------------

def _session_acts(executor, actions, status="completed", **extra):
    """세션 흉내: 시도마다 actions[i](root) 를 돌린 뒤(마지막 것을 반복) index 의 step 2 status 를 적는다.
    action 이 dict 를 돌려주면 그것을 _invoke_claude 반환값으로 쓴다(timedOut 등)."""
    calls = []

    def fake_invoke(step, preamble, attempt):
        calls.append(preamble)
        act = actions[min(len(calls), len(actions)) - 1]
        ret = act(Path(executor._root)) or {}
        if executor._index_file.exists():
            idx = json.loads(executor._index_file.read_text())
            for s in idx["steps"]:
                if s["step"] == step["step"]:
                    s["status"] = status
                    s.update(extra)
            executor._index_file.write_text(json.dumps(idx, ensure_ascii=False))
        return ret

    executor._invoke_claude = fake_invoke
    return calls


def _write(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


def _seed(g, root, files):
    for rel, text in files.items():
        _write(root, rel, text)
    g("add", "-A")
    g("commit", "-q", "-m", "seed")


def _step2_now(executor):
    return json.loads(executor._index_file.read_text())["steps"][2]


def _run_step(executor):
    with pytest.raises(SystemExit) as e:
        executor._execute_single_step({"step": 2, "name": "ui"}, "")
    return e.value.code


class TestSessionCommitDetected:
    """세션이 커밋하거나 브랜치를 바꾸면 재시도 없이 error. 세션 커밋은 되돌리지 않는다."""

    def _commit_in_session(self, g):
        def act(root):
            _write(root, "src/A.java", "class A {}\n")
            g("add", "src/A.java")
            g("commit", "-q", "-m", "session commit")
        return act

    def test_commit_is_error_without_retry_or_build(self, executor, git_repo, tmp_project):
        before = git_repo("rev-parse", "HEAD").strip()
        calls = _session_acts(executor, [self._commit_in_session(git_repo)], "completed", summary="UI")
        executor._build_cmd = "touch build-ran"
        assert _run_step(executor) == 1
        assert len(calls) == 1
        assert not (tmp_project / "build-ran").exists()
        s = _head_step2(git_repo)
        assert s["status"] == "error"
        assert s["error_message"].startswith("세션이 커밋함")
        assert before in s["error_message"]
        assert "summary" not in s
        subjects = git_repo("log", "--format=%s").splitlines()
        assert subjects[0] == f"{SUCCESS_MSG} 실패 기록"
        assert "session commit" in subjects  # 되돌리지 않는다

    def test_blocked_and_commit_is_error(self, executor, git_repo):
        _session_acts(executor, [self._commit_in_session(git_repo)], "blocked", blocked_reason="API 키")
        executor._build_cmd = "true"
        assert _run_step(executor) == 1
        s = _head_step2(git_repo)
        assert s["status"] == "error"
        assert "세션이 커밋함" in s["error_message"] and "API 키" in s["error_message"]

    def test_timeout_and_commit_reports_both(self, executor, git_repo):
        commit = self._commit_in_session(git_repo)

        def act(root):
            commit(root)
            return {"timedOut": True}

        _session_acts(executor, [act], "completed")
        executor._build_cmd = "true"
        assert _run_step(executor) == 1
        msg = _head_step2(git_repo)["error_message"]
        assert "세션 시간 초과" in msg and "세션이 커밋함" in msg

    def test_amend_is_detected_as_head_change(self, executor, git_repo):
        _session_acts(executor, [lambda root: git_repo("commit", "-q", "--amend", "--allow-empty", "-m", "rewritten")])
        executor._build_cmd = "true"
        assert _run_step(executor) == 1
        assert "HEAD 가 바뀜" in _head_step2(git_repo)["error_message"]

    def test_branch_switch_is_error_and_records_nothing(self, executor, git_repo, capsys):
        _session_acts(executor, [lambda root: git_repo("switch", "-q", "-c", "other")])
        executor._build_cmd = "touch build-ran"
        head_other = git_repo("rev-parse", "HEAD").strip()
        assert _run_step(executor) == 1
        assert "세션이 브랜치를 바꿈" in capsys.readouterr().out
        assert git_repo("rev-parse", "--abbrev-ref", "HEAD").strip() == "other"
        assert git_repo("rev-parse", "HEAD").strip() == head_other  # 상태 커밋을 하지 않았다

    def test_switch_to_branch_without_phase_dir_does_not_crash(self, executor, git_repo, capsys):
        _session_acts(executor, [lambda root: git_repo("switch", "-q", "--orphan", "empty")])
        executor._build_cmd = "true"
        assert _run_step(executor) == 1
        assert "세션이 브랜치를 바꿈" in capsys.readouterr().out
        assert not executor._index_file.exists()  # 엉뚱한 브랜치 트리에 phases 파일을 만들지 않았다

    def test_recovery_rerun_continues_on_session_commit(self, executor, git_repo):
        """복구: error 뒤 pending 으로 바꿔 재실행하면 트리가 깨끗해 트리 검사를 지나고, 세션 커밋 위에서 이어 돈다."""
        _session_acts(executor, [self._commit_in_session(git_repo)], "completed", summary="UI")
        executor._build_cmd = "true"
        assert _run_step(executor) == 1
        session_commit = git_repo("rev-parse", "HEAD~1").strip()

        idx = json.loads(executor._index_file.read_text())
        idx["steps"][2]["status"] = "pending"
        idx["steps"][2].pop("error_message", None)
        executor._index_file.write_text(json.dumps(idx, ensure_ascii=False))
        executor._check_clean_tree()  # phases/ 밖 변경이 없어 멈추지 않는다

        _session_acts(executor, [lambda root: _write(root, "src/B.java", "class B {}\n")], "completed", summary="UI")
        assert executor._execute_single_step({"step": 2, "name": "ui"}, "") is True
        git_repo("merge-base", "--is-ancestor", session_commit, "HEAD")  # check=True — 조상이 아니면 실패


TEST_SRC = "src/test/java/app/FooTest.java"
FOO_TEST = "class FooTest {\n    @Test\n    void a() {}\n\n    @Test\n    void b() {}\n}\n"
POM = "<project>\n  <properties>\n    <java.version>17</java.version>\n  </properties>\n</project>\n"
GRADLE = "plugins { id 'java' }\n\ndependencies {\n}\n"


class TestCriteriaWarnings:
    """판정 기준을 바꾸는 변경을 step 항목 criteria_warnings 에 적는다. 완료 판정은 그대로."""

    @pytest.fixture
    def seeded(self, executor, git_repo, tmp_project):
        _seed(git_repo, tmp_project, {TEST_SRC: FOO_TEST, "pom.xml": POM, "build.gradle": GRADLE})
        executor._build_cmd = "true"
        return git_repo

    def _complete(self, executor, *actions):
        _session_acts(executor, list(actions), "completed", summary="UI")
        assert executor._execute_single_step({"step": 2, "name": "ui"}, "") is True
        s = _step2_now(executor)
        assert s["status"] == "completed"
        return s.get("criteria_warnings")

    def test_deleted_test_file_warns(self, executor, seeded, tmp_project, capsys):
        w = self._complete(executor, lambda root: (root / TEST_SRC).unlink(missing_ok=True))
        assert w and any("테스트 파일 삭제" in x and TEST_SRC in x for x in w)
        assert "판정 기준 변경" in capsys.readouterr().out

    def test_deleted_hangul_test_file_shown_unquoted(self, executor, seeded, tmp_project):
        rel = "src/test/java/app/한글Test.java"
        _seed(seeded, tmp_project, {rel: FOO_TEST.replace("FooTest", "HanTest")})
        w = self._complete(executor, lambda root: (root / rel).unlink())
        assert w and any(rel in x for x in w)

    def test_renamed_test_file_does_not_warn(self, executor, seeded, tmp_project):
        def act(root):
            (root / TEST_SRC).rename(root / "src/test/java/app/BarTest.java")
        assert self._complete(executor, act) is None

    @pytest.mark.parametrize("line", ["    @Disabled", "    @Disabled(\"flaky\")", "    @Ignore",
                                      "    @DisabledOnOs(OS.WINDOWS)", "    @Test @Disabled"])
    def test_added_disable_annotation_warns(self, executor, seeded, tmp_project, line):
        new = FOO_TEST.replace("    @Test\n    void a()", f"{line}\n    @Test\n    void a()")
        w = self._complete(executor, lambda root: _write(root, TEST_SRC, new))
        assert w and any("테스트 비활성화" in x and TEST_SRC in x for x in w)

    def test_new_test_file_with_disabled_warns(self, executor, seeded, tmp_project):
        rel = "src/test/java/app/NewTest.java"
        w = self._complete(executor, lambda root: _write(root, rel, "class NewTest {\n  @Disabled\n  @Test void x() {}\n}\n"))
        assert w and any(rel in x for x in w)

    @pytest.mark.parametrize("line", ["    // @Disabled", "    /* @Disabled */", "     * @Disabled 는 쓰지 않는다"])
    def test_commented_annotation_does_not_warn(self, executor, seeded, tmp_project, line):
        new = FOO_TEST.replace("    @Test\n    void a()", f"{line}\n    @Test\n    void a()")
        assert self._complete(executor, lambda root: _write(root, TEST_SRC, new)) is None

    def test_moved_annotation_does_not_warn(self, executor, seeded, tmp_project):
        _seed(seeded, tmp_project, {TEST_SRC: FOO_TEST.replace("    @Test\n    void a()", "    @Disabled\n    @Test\n    void a()")})
        moved = FOO_TEST.replace("    @Test\n    void b()", "    @Disabled\n    @Test\n    void b()")
        assert self._complete(executor, lambda root: _write(root, TEST_SRC, moved)) is None

    def test_annotation_outside_test_sources_does_not_warn(self, executor, seeded, tmp_project):
        assert self._complete(executor, lambda root: _write(root, "src/main/java/app/Entity.java",
                                                            "class Entity {\n  @Ignore\n  int x;\n}\n")) is None

    @pytest.mark.parametrize("rel,old,new", [
        ("pom.xml", "<java.version>17</java.version>", "<java.version>17</java.version>\n    <skipTests>true</skipTests>"),
        ("pom.xml", "<java.version>17</java.version>", "<java.version>17</java.version>\n    <maven.test.skip>true</maven.test.skip>"),
        ("pom.xml", "<java.version>17</java.version>", "<java.version>17</java.version>\n    <testFailureIgnore>true</testFailureIgnore>"),
        ("build.gradle", "dependencies {", "test { enabled = false }\n\ndependencies {"),
        ("build.gradle", "dependencies {", "test {\n    ignoreFailures = true\n}\n\ndependencies {"),
        ("build.gradle", "dependencies {", "tasks.named('build') { dependsOn 'assemble' } // -x test\n\ndependencies {"),
    ])
    def test_build_file_test_skip_warns(self, executor, seeded, tmp_project, rel, old, new):
        text = (tmp_project / rel).read_text().replace(old, new)
        w = self._complete(executor, lambda root: _write(root, rel, text))
        assert w and any("빌드 파일" in x and rel in x for x in w)

    def test_skip_tests_false_does_not_warn(self, executor, seeded, tmp_project):
        text = POM.replace("<java.version>17</java.version>", "<java.version>17</java.version>\n    <skipTests>false</skipTests>")
        assert self._complete(executor, lambda root: _write(root, "pom.xml", text)) is None

    def test_build_file_unrelated_change_does_not_warn(self, executor, seeded, tmp_project):
        text = GRADLE.replace("dependencies {\n", "dependencies {\n    implementation 'x:y:1'\n")
        assert self._complete(executor, lambda root: _write(root, "build.gradle", text)) is None

    @pytest.mark.parametrize("rel", ["CLAUDE.md", ".claude/settings.json", "sub/CLAUDE.md"])
    def test_rule_file_change_warns(self, executor, seeded, tmp_project, rel):
        w = self._complete(executor, lambda root: _write(root, rel, "changed\n"))
        assert w and any("규칙 파일 변경" in x and rel in x for x in w)

    def test_no_change_has_no_field_even_if_session_planted_one(self, executor, seeded):
        _session_acts(executor, [lambda root: None], "completed", summary="UI", criteria_warnings=["심은 값"])
        assert executor._execute_single_step({"step": 2, "name": "ui"}, "") is True
        assert "criteria_warnings" not in _step2_now(executor)

    def test_retry_counts_inherited_change_once(self, executor, seeded, tmp_project):
        executor._build_cmd = "test -f marker || { touch marker; exit 1; }"
        w = self._complete(executor, lambda root: (root / TEST_SRC).unlink(missing_ok=True), lambda root: None)
        assert w is not None and len([x for x in w if TEST_SRC in x]) == 1

    def test_retry_that_restores_test_clears_field(self, executor, seeded, tmp_project):
        executor._build_cmd = "test -f marker || { touch marker; exit 1; }"
        w = self._complete(executor, lambda root: (root / TEST_SRC).unlink(missing_ok=True),
                           lambda root: _write(root, TEST_SRC, FOO_TEST))
        assert w is None

    def test_warning_recorded_on_final_failure_too(self, executor, seeded, tmp_project):
        _session_acts(executor, [lambda root: (root / TEST_SRC).unlink(missing_ok=True)], "completed")
        executor._build_cmd = "exit 1"
        assert _run_step(executor) == 1
        s = _head_step2(seeded)
        assert s["status"] == "error" and s.get("criteria_warnings")

    def test_scan_leaves_real_index_and_tree_alone(self, executor, seeded, tmp_project):
        base = seeded("rev-parse", "HEAD").strip()
        (tmp_project / TEST_SRC).unlink()
        _write(tmp_project, "src/main/java/app/Staged.java", "class Staged {}\n")
        seeded("add", "src/main/java/app/Staged.java")
        _write(tmp_project, "src/main/java/app/Untracked.java", "class U {}\n")
        cached, status = seeded("diff", "--cached", "--name-only"), seeded("status", "--porcelain", "-uall")
        w = executor._scan_criteria(base)
        assert any(TEST_SRC in x for x in w)
        assert seeded("diff", "--cached", "--name-only") == cached
        assert seeded("status", "--porcelain", "-uall") == status

    def test_scan_outside_git_returns_empty(self, executor):
        assert executor._scan_criteria(None) == []


class TestSessionCheckEdgeCases:
    """코덱스 검수 반영: 깨진 index·임시 파일 오류·빌드가 HEAD 를 바꾼 경우."""

    def test_violation_with_broken_index_still_records_error(self, executor, git_repo):
        def act(root):
            _write(root, "src/A.java", "class A {}\n")
            git_repo("add", "src/A.java")
            git_repo("commit", "-q", "-m", "session commit")
            executor._index_file.write_text('{"steps": null}')

        executor._invoke_claude = lambda step, preamble, attempt: act(Path(executor._root)) or {}
        executor._build_cmd = "true"
        assert _run_step(executor) == 1
        s = _head_step2(git_repo)
        assert s["status"] == "error" and "세션이 커밋함" in s["error_message"]

    def test_scan_temp_file_error_does_not_block(self, executor, git_repo, capsys):
        with patch("tempfile.mkstemp", side_effect=OSError("디스크 가득")):
            assert executor._scan_criteria(git_repo("rev-parse", "HEAD").strip()) == []
        assert "판정 기준 검사 실패" in capsys.readouterr().out

    def test_head_moved_by_build_is_not_blamed_on_next_session(self, executor, git_repo):
        # 첫 빌드가 (잘못 만든 빌드 스크립트로) 커밋하고 실패 → 다음 시도의 세션은 커밋하지 않았다.
        executor._build_cmd = ("test -f marker || { touch marker; git commit -q --allow-empty -m build-commit; exit 1; }")
        _session_acts(executor, [lambda root: None], "completed", summary="UI")
        assert executor._execute_single_step({"step": 2, "name": "ui"}, "") is True


class TestSessionCheckFailures:
    """관찰용 검사의 예외·HEAD 삭제·브랜치 전환 뒤 출력 저장이 본 흐름을 끊거나 다른 브랜치를 건드리지 않는다."""

    @pytest.mark.parametrize("exc", [
        UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte"),
        OSError("임시 index 를 지우지 못함"),
    ], ids=["unicode", "oserror"])
    def test_scan_exception_does_not_block_completion(self, executor, exc, capsys):
        _session_acts(executor, [lambda root: None], "completed", summary="UI")
        executor._commit_step = MagicMock()
        executor._scan_criteria = MagicMock(side_effect=exc)
        executor._build_cmd = "true"
        assert executor._execute_single_step({"step": 2, "name": "ui"}, "") is True
        assert _step2_now(executor)["status"] == "completed"
        assert "판정 기준 검사 실패" in capsys.readouterr().out

    def test_scan_exception_does_not_block_failure_record(self, executor):
        _session_acts(executor, [lambda root: None], "completed", summary="UI")
        executor._commit_state = MagicMock()
        executor._scan_criteria = MagicMock(side_effect=OSError("임시 index 를 지우지 못함"))
        executor._build_cmd = "exit 1"
        assert _run_step(executor) == 1
        assert _step2_now(executor)["status"] == "error"
        executor._commit_state.assert_called_once()

    def test_head_deleted_on_same_branch_is_violation(self, executor):
        msg = executor._session_git_violation(("a" * 40, "main"), (None, "main"))
        assert msg is not None and "HEAD 가 사라짐" in msg

    def test_head_deleted_in_session_records_error(self, executor, git_repo):
        _session_acts(executor, [lambda root: git_repo("update-ref", "-d", "refs/heads/main")])
        executor._build_cmd = "true"
        assert _run_step(executor) == 1
        s = _step2_now(executor)
        assert s["status"] == "error" and "HEAD 가 사라짐" in s["error_message"]

    def test_branch_switch_does_not_write_output_on_other_branch(self, executor, git_repo, tmp_project, monkeypatch, capsys):
        bin_dir = tmp_project / "bin"
        bin_dir.mkdir()
        script = bin_dir / "claude"
        script.write_text(f"#!{sys.executable}\nimport subprocess\n"
                          f"subprocess.run(['git', 'switch', '-q', '-c', 'other'], cwd={str(tmp_project)!r}, check=True)\n")
        script.chmod(0o755)
        monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
        executor._build_cmd = "true"
        assert _run_step(executor) == 1
        assert git_repo("rev-parse", "--abbrev-ref", "HEAD").strip() == "other"
        assert not (executor._phase_dir / "step2-output.json").exists()
        assert not list(executor._phase_dir.glob("step2-attempt*-output.json"))
        assert "세션이 브랜치를 바꿈" in capsys.readouterr().out


class TestSessionOutputNotCommitted:
    """세션 출력 파일(stepN-output.json)은 무시 규칙이 있든 없든 실행기가 만드는 커밋에 들어가지 않는다."""

    IGNORE = "phases/**/step*-output.json\n"

    def _repo(self, tmp_project, monkeypatch, ignore):
        if ignore:
            (tmp_project / ".gitignore").write_text(self.IGNORE)
        return _git_init(tmp_project, monkeypatch, ".")

    def _step2_done(self, executor, tmp_project, g):
        """step 2 를 마친 직후 모습: 코드·index 변경, 앞 step 과 이번 step 의 출력 파일, 세션이 해 둔 git add -A."""
        _write(tmp_project, "src/Ui.java", "class Ui {}\n")
        (executor._phase_dir / "step1-output.json").write_text("{}")
        (executor._phase_dir / "step2-output.json").write_text("{}")
        (executor._phase_dir / "step2-attempt1-output.json").write_text("{}")
        (executor._phase_dir / "step2-attempt2-output.json").write_text("{}")
        other = tmp_project / "phases" / "ABC-5678"  # 무시 규칙 없는 저장소에서 앞서 끝난 다른 phase
        other.mkdir()
        (other / "step0-output.json").write_text("{}")
        idx = json.loads(executor._index_file.read_text())
        idx["steps"][2]["status"] = "completed"
        executor._index_file.write_text(json.dumps(idx, ensure_ascii=False))
        g("add", "-A")

    @staticmethod
    def _subjects(g):
        return g("log", "--format=%s").splitlines()

    @pytest.mark.parametrize("ignore", [True, False], ids=["ignore-rule", "no-ignore-rule"])
    def test_step_commits(self, executor, tmp_project, monkeypatch, ignore):
        g = self._repo(tmp_project, monkeypatch, ignore)
        self._step2_done(executor, tmp_project, g)
        executor._commit_step(2, "ui")
        subjects = self._subjects(g)
        assert SUCCESS_MSG in subjects
        assert "[ABC-1234] step 2 산출물 기록" in subjects
        committed = _committed_files(g)
        assert "src/Ui.java" in committed
        assert "phases/ABC-1234/index.json" in committed
        assert "phases/ABC-1234/step1-output.json" not in committed
        assert "phases/ABC-1234/step2-output.json" not in committed
        assert "phases/ABC-5678/step0-output.json" not in committed
        assert not any("attempt" in f for f in committed)
        assert (executor._phase_dir / "step2-output.json").exists()
        assert (executor._phase_dir / "step2-attempt2-output.json").exists()

    @pytest.mark.parametrize("ignore", [True, False], ids=["ignore-rule", "no-ignore-rule"])
    def test_phase_done_commit(self, executor, tmp_project, monkeypatch, ignore):
        g = self._repo(tmp_project, monkeypatch, ignore)
        self._step2_done(executor, tmp_project, g)
        executor._finalize()
        assert self._subjects(g)[0] == "[ABC-1234] phase 완료"
        committed = _committed_files(g)
        assert "src/Ui.java" in committed
        assert "phases/ABC-1234/step1-output.json" not in committed
        assert "phases/ABC-1234/step2-output.json" not in committed
        assert "phases/ABC-5678/step0-output.json" not in committed
        assert not any("attempt" in f for f in committed)

    def test_attempt_output_matches_repo_ignore_rule(self, tmp_project, monkeypatch):
        # 이 저장소의 .gitignore 를 그대로 쓴다 — 시도별 파일 이름이 기존 무시 규칙에 들어가는지 본다.
        (tmp_project / ".gitignore").write_text((ex.ROOT / ".gitignore").read_text(encoding="utf-8"))
        g = _git_init(tmp_project, monkeypatch, ".")
        _write(tmp_project, "phases/ABC-1234/step2-attempt1-output.json", "{}")
        assert g("check-ignore", "phases/ABC-1234/step2-attempt1-output.json").strip() \
            == "phases/ABC-1234/step2-attempt1-output.json"


DEFAULT_TOOLS = ["Bash(./gradlew *)", "Bash(./mvnw *)"]


def _tools_in(cmd):
    i = cmd.index("--allowedTools")
    j = cmd.index("--output-format")
    return cmd[i + 1:j]


def _set_index(executor, **fields):
    idx = json.loads(executor._index_file.read_text())
    idx.update(fields)
    executor._index_file.write_text(json.dumps(idx, ensure_ascii=False))


def _denials_json(*items):
    return json.dumps({"type": "result", "subtype": "success", "permission_denials": [
        {"tool_name": n, "tool_input": i} for n, i in items]})


_REAL_POPEN = subprocess.Popen


def _popen_session(executor, stdout, argvs, mutate=None):
    """claude 호출만 흉내: argv 를 적고, index 의 step 2 를 completed 로 적은 뒤 stdout 을 돌려준다(git 등은 실제로 돈다)."""
    def fake(cmd, **kw):
        if cmd[0] != "claude":
            return _REAL_POPEN(cmd, **kw)
        argvs.append(cmd)
        idx = json.loads(executor._index_file.read_text())
        idx["steps"][2]["status"] = "completed"
        idx["steps"][2]["summary"] = "UI"
        if mutate:
            mutate(idx)
        executor._index_file.write_text(json.dumps(idx, ensure_ascii=False))
        return _fake_popen(stdout)
    return fake


class TestSessionPermissions:
    """세션은 편집 자동 승인 모드 + 승인 창 없음 + 빌드 래퍼 허용 목록으로 뜨고, phase 가 목록을 늘릴 수 있다."""

    def test_default_argv(self, executor):
        with patch("subprocess.Popen", return_value=_fake_popen()) as m:
            executor._invoke_claude({"step": 2, "name": "ui"}, "PRE\n", 1)
        cmd = m.call_args[0][0]
        assert cmd[:7] == ["claude", "-p", "--permission-mode", "acceptEdits",
                           "--permission-prompts", "none", "--allowedTools"]
        assert _tools_in(cmd) == DEFAULT_TOOLS
        assert cmd[-3:-1] == ["--output-format", "json"]
        assert cmd[-1].startswith("PRE\n")

    def test_phase_tools_appended(self, executor):
        _set_index(executor, allowed_tools=["Bash(docker compose *)"])
        executor._allowed_tools = executor._load_allowed_tools()
        with patch("subprocess.Popen", return_value=_fake_popen()) as m:
            executor._invoke_claude({"step": 2, "name": "ui"}, "PRE\n", 1)
        assert _tools_in(m.call_args[0][0]) == DEFAULT_TOOLS + ["Bash(docker compose *)"]

    def test_no_field_gives_defaults(self, executor):
        assert executor._load_allowed_tools() == DEFAULT_TOOLS

    @pytest.mark.parametrize("bad", ["Bash(x)", ["Bash(x)", 3], {"a": 1}, None, 5])
    def test_not_string_array_stops(self, executor, capsys, bad):
        _set_index(executor, allowed_tools=bad)
        with pytest.raises(SystemExit) as e:
            executor._load_allowed_tools()
        assert e.value.code == 1
        assert "ERROR" in capsys.readouterr().out

    @pytest.mark.parametrize("bad", ["", "  ", "--dangerously-skip-permissions", " -x"])
    def test_option_like_or_empty_entry_stops(self, executor, capsys, bad):
        _set_index(executor, allowed_tools=["Bash(make *)", bad])
        with pytest.raises(SystemExit) as e:
            executor._load_allowed_tools()
        assert e.value.code == 1
        assert "ERROR" in capsys.readouterr().out

    def test_run_loads_after_checkout(self, executor):
        order = []
        for name in ["_print_header", "_check_clean_tree", "_check_blockers", "_checkout_branch",
                     "_load_guardrails", "_ensure_created_at", "_execute_all_steps", "_finalize"]:
            setattr(executor, name, (lambda n: lambda *a, **k: order.append(n))(name))
        executor._load_build_command = lambda: "true"
        loaded = DEFAULT_TOOLS + ["Bash(make *)"]
        executor._load_allowed_tools = lambda: order.append("_load_allowed_tools") or loaded
        executor.run()
        assert executor._allowed_tools is loaded
        assert order.index("_checkout_branch") < order.index("_load_allowed_tools") < order.index("_execute_all_steps")
        # 잘못된 목록이 blocked(exit 2) 판정을 가리지 않게 차단 판정 뒤에 읽는다.
        assert order.index("_check_blockers") < order.index("_load_allowed_tools")

    def test_session_cannot_widen_its_own_list(self, executor):
        argvs = []
        plant = lambda idx: idx.update(allowed_tools=["Bash(*)"])
        executor._commit_step = MagicMock()
        executor._build_cmd = "test -f marker || { touch marker; exit 1; }"
        with patch("subprocess.Popen", side_effect=_popen_session(executor, _denials_json(), argvs, plant)):
            assert executor._execute_single_step({"step": 2, "name": "ui"}, "") is True
        assert len(argvs) == 2
        assert all(_tools_in(c) == DEFAULT_TOOLS for c in argvs)

    def test_rule_against_workarounds_in_prompt(self, executor):
        pre = executor._build_preamble("G", "")
        assert "우회하지 마라" in pre
        rule7 = pre.split("우회하지 마라")[1]
        assert "5번에 따라 중단" in rule7
        assert "blocked_reason" in rule7


class TestPermissionDenialsRecorded:
    """거부 내역은 화면과 step 필드에 남고, 판정은 바뀌지 않는다."""

    def _run(self, executor, stdout, mutate=None):
        argvs = []
        executor._commit_step = MagicMock()
        executor._build_cmd = "true"
        with patch("subprocess.Popen", side_effect=_popen_session(executor, stdout, argvs, mutate)):
            assert executor._execute_single_step({"step": 2, "name": "ui"}, "") is True
        return json.loads(executor._index_file.read_text())["steps"][2]

    def test_denials_shown_and_stored(self, executor, capsys):
        s = self._run(executor, _denials_json(
            ("Bash", {"command": "git commit -m x"}),
            ("Write", {"file_path": "/elsewhere/x.txt", "content": "FILE-BODY-NOT-STORED"}),
        ))
        out = capsys.readouterr().out
        assert "⚠ 권한 거부 2건 — Bash: git commit -m x; Write: /elsewhere/x.txt" in out
        assert s["status"] == "completed"
        assert s["permission_denials"] == ["Bash: git commit -m x", "Write: /elsewhere/x.txt"]
        assert "FILE-BODY-NOT-STORED" not in executor._index_file.read_text()

    def test_odd_items_do_not_break(self, executor):
        s = self._run(executor, _denials_json(("Bash", {"command": 3}), ("WebFetch", {"url": "https://example.invalid/a"}),
                                              ("Task", "not-a-dict")))
        assert s["permission_denials"] == ["Bash", "WebFetch: https://example.invalid/a", "Task"]

    def test_blocked_keeps_denials_and_exits_2(self, executor):
        executor._commit_state = MagicMock()
        def mutate(idx):
            idx["steps"][2]["status"] = "blocked"
            idx["steps"][2]["blocked_reason"] = "git push 거부됨"
        with patch("subprocess.Popen", side_effect=_popen_session(
                executor, _denials_json(("Bash", {"command": "git push"})), [], mutate)):
            with pytest.raises(SystemExit) as e:
                executor._execute_single_step({"step": 2, "name": "ui"}, "")
        assert e.value.code == 2
        s = json.loads(executor._index_file.read_text())["steps"][2]
        assert s["permission_denials"] == ["Bash: git push"]

    def test_retry_replaces_previous_attempt(self, executor, capsys):
        outs = iter([_denials_json(("Bash", {"command": "make clean"})), _denials_json()])
        argvs = []
        def fake(cmd, **kw):
            if cmd[0] != "claude":
                return _REAL_POPEN(cmd, **kw)
            return _popen_session(executor, next(outs), argvs)(cmd, **kw)
        executor._commit_step = MagicMock()
        executor._build_cmd = "test -f marker || { touch marker; exit 1; }"
        with patch("subprocess.Popen", side_effect=fake):
            assert executor._execute_single_step({"step": 2, "name": "ui"}, "") is True
        assert len(argvs) == 2
        assert "⚠ 권한 거부 1건 — Bash: make clean" in capsys.readouterr().out  # 1회차 거부는 화면에 남는다
        assert "permission_denials" not in json.loads(executor._index_file.read_text())["steps"][2]

    def test_lone_surrogate_is_written(self, executor):
        # JSON 이스케이프된 단독 서로게이트는 디코딩하면 UTF-8 로 쓸 수 없는 문자가 된다.
        stdout = '{"permission_denials": [{"tool_name": "Bash", "tool_input": {"command": "echo \\ud800 x"}}]}'
        s = self._run(executor, stdout)
        assert s["status"] == "completed"
        assert s["permission_denials"][0].startswith("Bash: echo ")
        assert s["permission_denials"][0].encode("utf-8")
        out = json.loads((executor._phase_dir / "step2-output.json").read_text(encoding="utf-8"))
        assert out["permissionDenials"] == s["permission_denials"]

    def test_unexpected_error_warns_and_continues(self, executor, capsys):
        executor.DENIAL_ITEM_MAX = None  # 요약 중 예상 밖 예외(TypeError)를 낸다
        s = self._run(executor, _denials_json(("Bash", {"command": "git push"})))
        assert "WARN: 권한 거부 기록을 읽지 못했다" in capsys.readouterr().out
        assert s["status"] == "completed"
        assert "permission_denials" not in s

    def test_long_item_is_cut(self, executor):
        s = self._run(executor, _denials_json(("Bash", {"command": "echo " + "a" * 500})))
        assert len(s["permission_denials"][0]) <= 120

    def test_none_removes_planted_field(self, executor, capsys):
        plant = lambda idx: idx["steps"][2].update(permission_denials=["심은 값"])
        s = self._run(executor, _denials_json(), plant)
        assert "permission_denials" not in s
        assert "권한 거부" not in capsys.readouterr().out

    @pytest.mark.parametrize("stdout", ["not json", "{}", '{"permission_denials": "x"}', '[1]'],
                             ids=["not-json", "no-key", "not-list", "not-object"])
    def test_unreadable_output_warns_and_continues(self, executor, capsys, stdout):
        s = self._run(executor, stdout)
        assert "WARN: 권한 거부 기록을 읽지 못했다" in capsys.readouterr().out
        assert s["status"] == "completed"
        assert "permission_denials" not in s

    def test_timeout_does_not_parse(self, executor, capsys):
        proc = _fake_popen("")
        proc.communicate.side_effect = [subprocess.TimeoutExpired("claude", 1), ("", "")]
        with patch("subprocess.Popen", return_value=proc), patch.object(ex.StepExecutor, "_kill_group"):
            out = executor._invoke_claude({"step": 2, "name": "ui"}, "PRE\n", 1)
        assert out["timedOut"] is True
        assert "권한 거부 기록" not in capsys.readouterr().out


class TestOldClaudeCli:
    """호출 인자를 모르는 Claude Code 는 재시도 없이 멈춘다."""

    @staticmethod
    def _claude_failing_with(tmp_path, monkeypatch, stderr_line):
        """rc 1·빈 stdout·stderr 한 줄을 내는 가짜 claude. 호출 횟수 파일을 돌려준다."""
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        calls = tmp_path / "calls"
        script = bin_dir / "claude"
        script.write_text(textwrap.dedent(f"""\
            #!{sys.executable}
            import sys
            open({str(calls)!r}, "a").write("x")
            sys.stderr.write({stderr_line + chr(10)!r})
            sys.exit(1)
            """))
        script.chmod(0o755)
        monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
        return calls

    def test_other_programs_unknown_option_is_not_old_cli(self, executor, tmp_path, monkeypatch, capsys):
        calls = self._claude_failing_with(tmp_path, monkeypatch, "helper: unknown option 'x'")
        executor._commit_state = MagicMock()
        executor._build_cmd = "true"
        with pytest.raises(SystemExit) as e:
            executor._execute_single_step({"step": 2, "name": "ui"}, "")
        assert e.value.code == 1
        assert calls.read_text() == "x" * ex.StepExecutor.MAX_RETRIES  # 기존 재시도 경로
        assert "v2.1.259" not in capsys.readouterr().out
        assert json.loads(executor._index_file.read_text())["steps"][2]["status"] == "error"

    def test_unknown_option_stops_without_retry(self, executor, tmp_path, monkeypatch, capsys):
        calls = self._claude_failing_with(tmp_path, monkeypatch, "error: unknown option '--permission-prompts'")
        executor._commit_state = MagicMock()
        executor._commit_step = MagicMock()
        executor._build_cmd = "true"
        before = executor._index_file.read_text()
        with pytest.raises(SystemExit) as e:
            executor._execute_single_step({"step": 2, "name": "ui"}, "")
        assert e.value.code == 1
        assert calls.read_text() == "x"
        out = capsys.readouterr().out
        assert "error: unknown option '--permission-prompts'" in out
        assert "v2.1.259" in out
        assert executor._index_file.read_text() == before
        executor._commit_state.assert_not_called()


class TestSessionCannotChangeAllowedTools:
    """세션이 phase index 의 allowed_tools 를 바꾸면 실행기가 세션 전 값으로 되돌리고 경고한다. 판정은 그대로."""

    def _run(self, executor, mutate, status="completed"):
        def m(idx):
            mutate(idx)
            if status == "blocked":
                idx["steps"][2]["status"] = "blocked"
                idx["steps"][2]["blocked_reason"] = "키 없음"
        executor._commit_step = MagicMock()
        executor._commit_state = MagicMock()
        executor._build_cmd = "true"
        with patch("subprocess.Popen", side_effect=_popen_session(executor, _denials_json(), [], m)):
            if status == "blocked":
                with pytest.raises(SystemExit) as e:
                    executor._execute_single_step({"step": 2, "name": "ui"}, "")
                assert e.value.code == 2
            else:
                assert executor._execute_single_step({"step": 2, "name": "ui"}, "") is True
        return json.loads(executor._index_file.read_text())

    def test_added_field_is_removed(self, executor, capsys):
        idx = self._run(executor, lambda i: i.update(allowed_tools=["Bash(*)"]))
        assert "allowed_tools" not in idx
        assert idx["steps"][2]["status"] == "completed"
        assert "⚠ 세션이 allowed_tools 를 바꿨다" in capsys.readouterr().out

    def test_changed_field_is_restored(self, executor, capsys):
        _set_index(executor, allowed_tools=["Bash(make *)"])
        idx = self._run(executor, lambda i: i["allowed_tools"].append("Bash(*)"))
        assert idx["allowed_tools"] == ["Bash(make *)"]
        assert "⚠ 세션이 allowed_tools 를 바꿨다" in capsys.readouterr().out

    def test_removed_field_is_restored(self, executor):
        _set_index(executor, allowed_tools=["Bash(make *)"])
        idx = self._run(executor, lambda i: i.pop("allowed_tools"))
        assert idx["allowed_tools"] == ["Bash(make *)"]

    def test_restored_on_blocked(self, executor):
        idx = self._run(executor, lambda i: i.update(allowed_tools=["Bash(*)"]), status="blocked")
        assert "allowed_tools" not in idx
        assert idx["steps"][2]["status"] == "blocked"

    def test_untouched_gives_no_warning(self, executor, capsys):
        _set_index(executor, allowed_tools=["Bash(make *)"])
        idx = self._run(executor, lambda i: None)
        assert idx["allowed_tools"] == ["Bash(make *)"]
        assert "allowed_tools 를 바꿨다" not in capsys.readouterr().out


# ---------------------------------------------------------------------------
# 범위 밖 변경 경고(scope_warnings)
# ---------------------------------------------------------------------------

APP = "src/main/java/app/**"
CTL = "other/Ctl.java"
SCOPE_SEED = {
    "src/main/java/app/A.java": "class A {}\n",
    "src/main/java/app/Old.java": "class Old {}\n",
    "other/Out.java": "class Out {}\n",
    "other/Del.java": "class Del {}\n",
    ".gitignore": "build/\ngen/\n",
}


def _scope_md(*items, body=None):
    """step 파일. items 는 「범위」 칸의 목록 줄(백틱 경로). body 를 주면 칸 본문을 그대로 쓴다."""
    inner = body if body is not None else "\n".join(f"- `{x}`" for x in items)
    return ("# Step 2: UI\n\n## 작업\n\nUI를 구현하세요.\n\n## 범위\n\n이 step이 만들거나 고치는 경로다.\n\n"
            f"{inner}\n\n여기 없는 경로는 고치지 않는다.\n\n## Acceptance Criteria\n\n```bash\n./gradlew build\n```\n")


class TestScopeMatch:
    """「범위」 패턴 뜻: 요소 단위, ** 는 디렉터리 0개 이상(끝이면 1개 이상), glob 없으면 그 아래 전부."""

    @pytest.mark.parametrize("pattern,path,hit", [
        ("src/main/java/com/example/order/**", "src/main/java/com/example/order/A.java", True),
        ("src/main/java/com/example/order/**", "src/main/java/com/example/order/sub/B.java", True),
        ("src/**/A.java", "src/A.java", True),
        ("src/**/A.java", "src/x/y/A.java", True),
        ("src/**", "src/a", True),
        ("src/**", "src", False),
        ("src/", "src/a/B.java", True),
        ("src", "src/a/B.java", True),
        ("src", "src", True),
        ("src/A.java", "src/A.java", True),
        ("src/*.java", "src/A.java", True),
        ("src/*.java", "src/sub/A.java", False),
        ("src", "srcx/a", False),
        ("src/a**b", "src/aXb", True),
        ("src/a**b", "src/a/b", False),
        ("src/?.java", "src/A.java", False),
        ("src/?.java", "src/?.java", True),
        ("src/[ab].java", "src/a.java", False),
        ("./src", "src/A.java", False),
        ("/src", "src/A.java", False),
        ("{저장소 루트 기준 상대 경로}", "src/A.java", False),
    ])
    def test_pattern(self, pattern, path, hit):
        assert ex.StepExecutor._scope_match(pattern, path) is hit

    def test_many_double_stars_finish_fast(self):
        # 따로 띄운 프로세스에서 재어, 느린 구현이면 시간 상한에서 끊고 실패로 남긴다.
        code = ("import sys, time; sys.path.insert(0, sys.argv[1]); import execute as ex; t = time.monotonic(); "
                "r = ex.StepExecutor._scope_match('**/' * 12 + 'A.java', '/'.join(['d'] * 20) + '/B.java'); "
                "print(r, time.monotonic() - t)")
        r = subprocess.run([sys.executable, "-c", code, str(Path(__file__).parent)],
                           capture_output=True, text=True, timeout=10)
        hit, sec = r.stdout.split()
        assert hit == "False" and float(sec) < 1.0


class TestReadScope:
    """「범위」 칸 읽기: 옛 양식은 None, 「없음」은 빈 목록, 그 밖의 꼴은 읽기 실패(ValueError)."""

    def test_list_lines(self):
        text = _scope_md(APP, "src/test/java/app/ATest.java")
        assert ex.StepExecutor._read_scope(text) == [APP, "src/test/java/app/ATest.java"]

    def test_indented_and_star_bullets(self):
        text = _scope_md(body="  - `a/**`\n* `b.java`")
        assert ex.StepExecutor._read_scope(text) == ["a/**", "b.java"]

    def test_old_template_without_heading(self):
        assert ex.StepExecutor._read_scope("# Step 2: UI\n\nUI를 구현하세요.") is None

    def test_none_word_gives_empty_scope(self):
        assert ex.StepExecutor._read_scope(_scope_md(body="없음")) == []

    def test_fenced_fake_heading_is_skipped(self):
        text = ("# Step\n\n````markdown\n## 범위\n\n- `fake/**`\n```\n## 범위\n- `fake2/**`\n````\n\n"
                "~~~\n## 범위\n- `fake3/**`\n~~~\n\n" + _scope_md("real/**").split("\n", 1)[1])
        assert ex.StepExecutor._read_scope(text) == ["real/**"]

    def test_section_ends_at_next_heading(self):
        text = _scope_md("a/**") + "\n## 금지사항\n\n- `b/**` 를 고치지 마라\n"
        assert ex.StepExecutor._read_scope(text) == ["a/**"]

    @pytest.mark.parametrize("body", [
        "목록을 적지 않았다",
        "- 백틱 없는 경로 src/A.java",
        "- `src/A.java` 와 `src/B.java`",
    ], ids=["no-list-no-none", "no-backtick", "two-backticks"])
    def test_unreadable(self, body):
        with pytest.raises(ValueError):
            ex.StepExecutor._read_scope(_scope_md(body=body))


class TestScopeWarnings:
    """step 시작 HEAD 대비 「범위」 밖 변경을 scope_warnings 에 적는다. 판정은 그대로."""

    @pytest.fixture
    def seeded(self, executor, git_repo, tmp_project):
        _seed(git_repo, tmp_project, SCOPE_SEED)
        _write(tmp_project, "gen/x.txt", "generated\n")
        git_repo("add", "-f", "gen/x.txt")
        git_repo("commit", "-q", "-m", "tracked generated file")
        executor._build_cmd = "true"
        return git_repo

    def _complete(self, executor, scope_text, *actions, **extra):
        (executor._phase_dir / "step2.md").write_text(scope_text)
        _session_acts(executor, list(actions), "completed", summary="UI", **extra)
        assert executor._execute_single_step({"step": 2, "name": "ui"}, "") is True
        s = _step2_now(executor)
        assert s["status"] == "completed"
        return s.get("scope_warnings")

    @staticmethod
    def _ctl(root):
        _write(root, CTL, "class Ctl {}\n")

    # --- 경고 없음(같은 step 에 범위 밖 대조 파일 하나를 두어 그 경로만 경고되는지 본다) ---

    def test_inside_changes_do_not_warn(self, executor, seeded, tmp_project):
        def act(root):
            _write(root, "src/main/java/app/New.java", "class New {}\n")
            _write(root, "src/main/java/app/A.java", "class A { int x; }\n")
            (root / "src/main/java/app/Old.java").unlink()
            self._ctl(root)
        assert self._complete(executor, _scope_md(APP), act) == [f"범위 밖 변경: {CTL}"]

    def test_phases_paths_do_not_warn(self, executor, seeded, tmp_project):
        _write(tmp_project, "phases/OTHER-1/step0.md", "다른 phase 의 미커밋 파일\n")

        def act(root):
            _write(root, "phases/ABC-1234/step2-output.json", "{}\n")
            _write(root, "phases/ABC-1234/step1-output.json", "{}\n")
            _write(root, "phases/ABC-1234/step2-attempt1-output.json", "{}\n")
            with open(root / "phases/ABC-1234/step2.md", "a") as f:
                f.write("\n세션이 덧붙인 줄\n")
            self._ctl(root)
        assert self._complete(executor, _scope_md(APP), act) == [f"범위 밖 변경: {CTL}"]

    def test_old_template_has_no_field_and_no_warn(self, executor, seeded, tmp_project, capsys):
        w = self._complete(executor, "# Step 2: UI\n\nUI를 구현하세요.\n", self._ctl, scope_warnings=["심은 값"])
        assert w is None
        assert "범위" not in capsys.readouterr().out

    def test_rename_with_both_sides_in_scope(self, executor, seeded, tmp_project):
        def act(root):
            (root / "src/main/java/app/Old.java").rename(root / "src/main/java/app/Renamed.java")
            self._ctl(root)
        assert self._complete(executor, _scope_md(APP), act) == [f"범위 밖 변경: {CTL}"]

    def test_ignored_untracked_output_does_not_warn(self, executor, seeded, tmp_project):
        def act(root):
            _write(root, "build/classes/A.class", "bytes\n")
            self._ctl(root)
        assert self._complete(executor, _scope_md(APP), act) == [f"범위 밖 변경: {CTL}"]

    def test_directory_prefix_patterns(self, executor, seeded, tmp_project):
        def act(root):
            _write(root, "src/a/B.java", "class B {}\n")
            _write(root, "srcx/a/C.java", "class C {}\n")
        assert self._complete(executor, _scope_md("src"), act) == ["범위 밖 변경: srcx/a/C.java"]

    def test_session_widening_scope_keeps_warning(self, executor, seeded, tmp_project):
        def act(root):
            step = root / "phases/ABC-1234/step2.md"
            step.write_text(step.read_text().replace(f"- `{APP}`", f"- `{APP}`\n- `{CTL}`"))
            self._ctl(root)
        assert self._complete(executor, _scope_md(APP), act) == [f"범위 밖 변경: {CTL}"]

    def test_missing_step_file_skips_check(self, executor, seeded, tmp_project, capsys):
        # 실제 _invoke_claude 의 「step 파일 없음」 종료를 탄다 — 범위 검사는 건너뛰고 종료·기록·커밋은 그대로다.
        (executor._phase_dir / "step2.md").unlink()
        index_before = executor._index_file.read_text()
        head_before = seeded("rev-parse", "HEAD")
        assert _run_step(executor) == 1
        out = capsys.readouterr().out
        assert "step2.md not found" in out
        assert "범위" not in out
        assert executor._index_file.read_text() == index_before
        assert "scope_warnings" not in _step2_now(executor)
        assert seeded("rev-parse", "HEAD") == head_before

    def test_value_before_build_excludes_phases(self, executor, seeded, tmp_project):
        (executor._phase_dir / "step2.md").write_text(_scope_md(APP))

        def act(root):
            _write(root, "phases/ABC-1234/step2-output.json", "{}\n")
            _write(root, "phases/ABC-1234/notes.md", "메모\n")
            self._ctl(root)
        _session_acts(executor, [act], "blocked", blocked_reason="API 키")
        assert _run_step(executor) == 2
        assert _head_step2(seeded)["scope_warnings"] == [f"범위 밖 변경: {CTL}"]

    # --- 경고 있음 ---

    def test_out_of_scope_modify_add_delete(self, executor, seeded, tmp_project, capsys):
        def act(root):
            _write(root, "other/Out.java", "class Out { int x; }\n")
            _write(root, "other/New.java", "class New {}\n")
            (root / "other/Del.java").unlink()
        w = self._complete(executor, _scope_md(APP), act)
        assert sorted(w) == ["범위 밖 변경: other/Del.java", "범위 밖 변경: other/New.java",
                             "범위 밖 변경: other/Out.java"]
        out = capsys.readouterr().out
        assert "  ⚠ 범위 밖 변경 3건 — " in out and "other/Out.java" in out

    def test_rename_with_one_side_out_of_scope(self, executor, seeded, tmp_project):
        def act(root):
            (root / "src/main/java/app/Old.java").rename(root / "other/Old.java")
        assert self._complete(executor, _scope_md(APP), act) == ["범위 밖 변경: other/Old.java"]

    def test_rename_into_scope_warns_on_old_path(self, executor, seeded, tmp_project):
        def act(root):
            (root / "other/Out.java").rename(root / "src/main/java/app/Out.java")
        assert self._complete(executor, _scope_md(APP), act) == ["범위 밖 변경: other/Out.java"]

    def test_check_leaves_real_index_and_tree_alone(self, executor, seeded, tmp_project):
        base = seeded("rev-parse", "HEAD").strip()
        _write(tmp_project, "other/Out.java", "class Out { int x; }\n")
        _write(tmp_project, "other/Staged.java", "class Staged {}\n")
        seeded("add", "other/Staged.java")
        _write(tmp_project, "other/Untracked.java", "class U {}\n")
        cached, status = seeded("diff", "--cached", "--name-only"), seeded("status", "--porcelain", "-uall")
        paths = executor._scope_warnings(base, [APP])
        assert sorted(paths) == ["other/Out.java", "other/Staged.java", "other/Untracked.java"]
        assert seeded("diff", "--cached", "--name-only") == cached
        assert seeded("status", "--porcelain", "-uall") == status

    def test_single_star_does_not_cross_directories(self, executor, seeded, tmp_project):
        def act(root):
            _write(root, "src/A.java", "class A {}\n")
            _write(root, "src/sub/A.java", "class A {}\n")
        assert self._complete(executor, _scope_md("src/*.java"), act) == ["범위 밖 변경: src/sub/A.java"]

    def test_none_scope_warns_on_code_change(self, executor, seeded, tmp_project):
        def act(root):
            _write(root, "src/main/java/app/A.java", "class A { int x; }\n")
        w = self._complete(executor, _scope_md(body="없음"), act)
        assert w == ["범위 밖 변경: src/main/java/app/A.java"]

    def test_tracked_file_matching_ignore_warns(self, executor, seeded, tmp_project):
        def act(root):
            _write(root, "gen/x.txt", "regenerated\n")
        assert self._complete(executor, _scope_md(APP), act) == ["범위 밖 변경: gen/x.txt"]

    def test_hangul_and_space_path_shown_as_is(self, executor, seeded, tmp_project):
        rel = "docs/설계 노트/주문 흐름.md"

        def act(root):
            _write(root, rel, "메모\n")
        assert self._complete(executor, _scope_md(APP), act) == [f"범위 밖 변경: {rel}"]

    def test_build_change_is_caught_after_build(self, executor, seeded, tmp_project):
        executor._build_cmd = "echo built >> other/Out.java"

        def act(root):
            _write(root, "src/main/java/app/A.java", "class A { int x; }\n")
        assert self._complete(executor, _scope_md(APP), act) == ["범위 밖 변경: other/Out.java"]
        assert _head_step2(seeded).get("scope_warnings") == ["범위 밖 변경: other/Out.java"]

    def test_more_than_20_is_cut(self, executor, seeded, tmp_project, capsys):
        def act(root):
            for i in range(25):
                _write(root, f"other/many/F{i:02d}.java", "class F {}\n")
        w = self._complete(executor, _scope_md(APP), act)
        assert len(w) == 21
        assert w[:20] == [f"범위 밖 변경: other/many/F{i:02d}.java" for i in range(20)]
        assert w[20] == "외 5건"
        assert "  ⚠ 범위 밖 변경 25건 — " in capsys.readouterr().out

    # --- 읽기 실패 ---

    @pytest.mark.parametrize("body", [
        "목록을 적지 않았다",
        "- 백틱 없는 경로 src/A.java",
        "- `src/A.java` 와 `src/B.java`",
    ], ids=["no-list-no-none", "no-backtick", "two-backticks"])
    def test_unreadable_scope_warns_once_and_keeps_verdict(self, executor, seeded, tmp_project, capsys, body):
        executor._build_cmd = "test -f marker || { touch marker; exit 1; }"
        w = self._complete(executor, _scope_md(body=body), self._ctl, scope_warnings=["심은 값"])
        assert w is None
        assert capsys.readouterr().out.count("WARN: 범위 검사 실패 — ") == 1
        assert SUCCESS_MSG in seeded("log", "--format=%s").splitlines()


class TestScopeCheckDoesNotChangeVerdict:
    """범위 검사가 예외를 던져도 completed·blocked·error·재시도의 종료 코드·기록·커밋이 그대로다."""

    @pytest.fixture
    def boom(self, executor, git_repo, tmp_project):
        _seed(git_repo, tmp_project, SCOPE_SEED)
        (executor._phase_dir / "step2.md").write_text(_scope_md(APP))
        executor._scope_warnings = MagicMock(side_effect=RuntimeError("범위 검사 폭발"))
        return executor._scope_warnings

    @staticmethod
    def _act(root):
        _write(root, "src/main/java/app/A.java", "class A { int x; }\n")

    @staticmethod
    def _state_commit_only(g):
        """마지막 커밋은 phases/ 아래만 담고, 세션의 코드 변경은 작업 트리에 남는다."""
        paths = g("show", "--name-only", "--format=", "HEAD").split()
        assert paths and all(p.startswith("phases/") for p in paths)
        assert " M src/main/java/app/A.java" in g("status", "--porcelain").splitlines()

    def test_completed(self, executor, git_repo, boom, capsys):
        calls = _session_acts(executor, [self._act], "completed", summary="UI")
        executor._build_cmd = "true"
        assert executor._execute_single_step({"step": 2, "name": "ui"}, "") is True
        assert len(calls) == 1
        assert SUCCESS_MSG in git_repo("log", "--format=%s").splitlines()
        assert git_repo("status", "--porcelain") == ""
        s = _head_step2(git_repo)
        assert s["status"] == "completed" and "scope_warnings" not in s
        assert boom.call_count == 2  # 판정 전 1회 + 빌드 뒤 1회
        assert capsys.readouterr().out.count("WARN: 범위 검사 실패 — ") == 2

    def test_blocked(self, executor, git_repo, boom, capsys):
        _session_acts(executor, [self._act], "blocked", blocked_reason="API 키")
        executor._build_cmd = "true"
        assert _run_step(executor) == 2
        s = _head_step2(git_repo)
        assert s["status"] == "blocked" and "scope_warnings" not in s
        assert git_repo("log", "-1", "--format=%s").strip() == f"{SUCCESS_MSG} 중단 기록"
        self._state_commit_only(git_repo)
        assert boom.call_count == 1
        assert "WARN: 범위 검사 실패 — " in capsys.readouterr().out

    def test_error_after_retries(self, executor, git_repo, boom, capsys):
        calls = _session_acts(executor, [self._act], "completed", summary="UI")
        executor._build_cmd = "exit 1"
        assert _run_step(executor) == 1
        assert len(calls) == ex.StepExecutor.MAX_RETRIES
        s = _head_step2(git_repo)
        assert s["status"] == "error" and "scope_warnings" not in s
        assert s["error_message"].startswith(f"[{ex.StepExecutor.MAX_RETRIES}회 시도 후 실패]")
        assert git_repo("log", "-1", "--format=%s").strip() == f"{SUCCESS_MSG} 실패 기록"
        assert SUCCESS_MSG not in git_repo("log", "--format=%s").splitlines()
        self._state_commit_only(git_repo)
        assert boom.call_count == ex.StepExecutor.MAX_RETRIES
        assert "WARN: 범위 검사 실패 — " in capsys.readouterr().out

    def test_retry_then_completed(self, executor, git_repo, boom, capsys):
        calls = _session_acts(executor, [self._act], "completed", summary="UI")
        executor._build_cmd = "test -f marker || { touch marker; echo BUILD-BOOM; exit 1; }"
        assert executor._execute_single_step({"step": 2, "name": "ui"}, "") is True
        assert len(calls) == 2 and "BUILD-BOOM" in calls[1]
        assert SUCCESS_MSG in git_repo("log", "--format=%s").splitlines()
        assert "scope_warnings" not in _step2_now(executor)
        assert boom.call_count == 3  # 시도 2회 + 빌드 뒤 1회
        assert "WARN: 범위 검사 실패 — " in capsys.readouterr().out

    def test_git_failure_outside_repo_warns_and_completes(self, executor, capsys):
        (executor._phase_dir / "step2.md").write_text(_scope_md(APP))
        executor._commit_step = MagicMock()
        _session_acts(executor, [lambda root: None], "completed", summary="UI")
        executor._build_cmd = "true"
        assert executor._execute_single_step({"step": 2, "name": "ui"}, "") is True
        s = _step2_now(executor)
        assert s["status"] == "completed" and "scope_warnings" not in s
        assert "WARN: 범위 검사 실패 — " in capsys.readouterr().out
        executor._commit_step.assert_called_once()

    def test_criteria_warnings_and_denials_unchanged(self, executor, git_repo, boom, tmp_project):
        _seed(git_repo, tmp_project, {TEST_SRC: FOO_TEST})

        def act(root):
            (root / TEST_SRC).unlink()
            return {"permissionDenials": ["Bash: git push"]}
        _session_acts(executor, [act], "completed", summary="UI")
        executor._build_cmd = "true"
        assert executor._execute_single_step({"step": 2, "name": "ui"}, "") is True
        s = _step2_now(executor)
        assert s["criteria_warnings"] == [f"테스트 파일 삭제: {TEST_SRC}"]
        assert s["permission_denials"] == ["Bash: git push"]
        assert boom.called


# ---------------------------------------------------------------------------
# 머리말: 인계에 「막다른 길」·「미확인」 적기
# ---------------------------------------------------------------------------

class TestPreambleDeadEnds:
    """세션 인계(summary·blocked_reason·error_message)에 해 본 방법·안 된 이유와 확인하지 못한 것을 적게 한다.
    낱말이 아니라 적용 조건·기록 필드·구분 지시가 이어진 구절을 본다."""

    UNVERIFIED = "아직 확인하지 못한 것이나 실행하지 못한 검증이 있으면 실제로 본 것과 구분해 `미확인: …` 으로"
    TRIED = "해 본 방법이 있으면 그 방법과 안 된 이유."

    @staticmethod
    def _line(pre, marker):
        return next(l for l in pre.splitlines() if marker in l)

    def test_completed_line_rules(self, executor):
        line = self._line(executor._build_preamble("", ""), '→ "completed"')
        dead = "해 봤는데 안 된 방법 중 다음 step이 알아야 하는 것이 있으면 `막다른 길: 방법 — 안 된 이유` 로 적는다."
        unv = "완료 기준 밖에서 확인하지 못한 것이 있으면 summary 맨 끝에 `미확인: …` 으로 적는다"
        assert dead in line and unv in line
        assert line.index(dead) < line.index(unv)
        assert "(둘 다 적으면 `막다른 길: …` 다음에 `미확인: …`)" in line
        assert "확인하지 않은 것을 확인한 것처럼 적지 않는다." in line
        assert "해당하는 것이 없으면 적지 않는다(`미확인: 없음` 을 채우지 않는다)" in line

    def test_unverified_does_not_replace_acceptance(self, executor):
        line = self._line(executor._build_preamble("", ""), '→ "completed"')
        assert ("AC를 확인하지 못했거나, 「보여야 하는 것」이 있는데 그것을 확인하지 못했으면 "
                "\"completed\"가 아니다 — `미확인` 으로 대신하지 않는다.") in line
        assert "「보여야 하는 것」이 있으면 그것을 직접 확인한 뒤에만" in line  # 옛 양식 조건은 그대로

    def test_summary_stays_one_line(self, executor):
        line = self._line(executor._build_preamble("", ""), '→ "completed"')
        assert '"summary"(산출물과 확인한 결과를 줄바꿈 없이 한 줄로, 다음 step이 알아야 하는 것만)' in line

    def test_blocked_line_rules(self, executor):
        line = self._line(executor._build_preamble("", ""), '→ "blocked"')
        assert f'"blocked_reason"(해당 조건과 실제로 본 것. {self.TRIED} {self.UNVERIFIED}) 기록 후 즉시 중단' in line

    def test_error_line_rules(self, executor):
        line = self._line(executor._build_preamble("", ""), '→ "error"')
        assert f'"error_message"(마지막 에러. {self.TRIED} {self.UNVERIFIED}) 기록' in line

    def test_verdict_order_kept(self, executor):
        pre = executor._build_preamble("", "")
        assert pre.index('→ "blocked"') < pre.index('→ "completed"') < pre.index('→ "error"')

    def test_retry_section_carries_dead_ends(self, executor):
        pre = executor._build_preamble("", "", prev_error="타입 에러 발생")
        section = pre[pre.index("이전 시도 실패"):pre.index("## 작업 규칙")]
        assert "타입 에러 발생" in section
        assert ("위에 적힌 막다른 길(해 본 방법과 안 된 이유)은 같은 조건에서 다시 시도하지 마라. "
                "안 된 이유가 지금은 해당하지 않으면 다시 써도 된다. 판정은 아래 작업 규칙 5번 순서 그대로다.") in section
        assert "판정은 아래 작업 규칙 5번 순서 그대로다." in section
        assert ('이번 시도를 "blocked"로 끝내면 "blocked_reason"에, "error"로 끝내면 "error_message"에 '
                "앞 시도의 막다른 길 중 아직 유효한 것을 짧게 이어 적어라.") in section
        assert "실행기는 직전 실패 한 건만 다음 시도에 넘긴다." in section

    def test_retry_line_absent_without_prev_error(self, executor):
        pre = executor._build_preamble("", "")
        assert "같은 조건에서 다시 시도하지 마라" not in pre and "직전 실패 한 건만" not in pre

    def test_only_item_5_changes_without_prev_error(self, executor):
        pre = executor._build_preamble("G", "CTX\n\n")
        assert pre.startswith(
            "당신은 TestProject 프로젝트의 개발자입니다. 아래 step을 수행하세요.\n\n"
            "이 step이 \"completed\"로 끝나면 실행기가 이 커맨드를 프로젝트 루트에서 다시 돌려 통과해야 완료로 확정한다: "
            "`./gradlew build`\n"
            + SESSION_LINE + "\n"
            "G\n\n---\n\nCTX\n\n## 작업 규칙\n\n"
            "1. 이전 step에서 작성된 코드를 확인하고 일관성을 유지하라.\n"
            "2. 이 step에 명시된 작업만 수행하라. 추가 기능이나 파일을 만들지 마라.\n"
            "3. 기존 테스트를 깨뜨리지 마라.\n"
            "4. AC(Acceptance Criteria) 검증을 직접 실행하라. AC 커맨드는 적힌 그대로 한 줄만 실행한다 — "
            "파이프(`|`)·`;`·`&&`·리다이렉션(`>`)·`cd`·서브셸로 다른 명령과 잇거나 감싸지 않는다. "
            "이유: 다른 명령과 잇거나 감싸면 그 호출 전체가 권한 제한으로 거부될 수 있다. "
            "출력이나 결과 파일은 커맨드가 끝난 뒤 따로 읽는다.\n"
            "5. /phases/ABC-1234/index.json의 해당 step status를 업데이트하라. 위에서부터 차례로 판정한다:\n")
        assert pre.endswith(
            "\n6. 커밋하지 마라. 실행기가 AC 빌드를 다시 돌려 통과하면 커밋한다.\n"
            "7. 권한이 거부된 명령을 다른 방법으로 우회하지 마라. "
            "다른 명령과 이어 붙이거나 감싸서 거부된 것이면, 허용된 커맨드를 단독으로 다시 실행하는 것은 우회가 아니다. "
            "그 거부 때문에 필수 작업이나 검증을 진행할 수 없으면 "
            "5번에 따라 중단하고 \"blocked_reason\" 에 거부된 명령을 적어라.\n\n---\n\n")

    def test_ac_command_runs_alone(self, executor):
        line = self._line(executor._build_preamble("", ""), "4. AC(Acceptance Criteria)")
        assert "AC 커맨드는 적힌 그대로 한 줄만 실행한다" in line
        assert "다른 명령과 잇거나 감싸면 그 호출 전체가 권한 제한으로 거부될 수 있다." in line
        assert "출력이나 결과 파일은 커맨드가 끝난 뒤 따로 읽는다." in line

    def test_rerunning_alone_is_not_bypass(self, executor):
        line = self._line(executor._build_preamble("", ""), "7. 권한이 거부된")
        assert line.startswith("7. 권한이 거부된 명령을 다른 방법으로 우회하지 마라. "
                               "다른 명령과 이어 붙이거나 감싸서 거부된 것이면, "
                               "허용된 커맨드를 단독으로 다시 실행하는 것은 우회가 아니다. 그 거부 때문에")


# ---------------------------------------------------------------------------
# 변경 없이 실패한 시도는 재시도하지 않는다
# ---------------------------------------------------------------------------

A_SRC = "src/main/java/app/A.java"
NO_CHANGE = "[변경 없이 실패 — 재시도하지 않음]"


def _ok(act=None):
    """세션 대역 동작: act(root) 를 돌리고 exit code 0 으로 끝난 것처럼 돌려준다."""
    def run(root):
        if act:
            act(root)
        return {"exitCode": 0}
    return run


class TestNoChangeNoRetry:
    """세션이 exit 0 으로 끝나고 phases/ 밖을 하나도 바꾸지 않은 채 실패하면 재시도하지 않고 error 로 끝낸다."""

    @pytest.fixture
    def repo(self, executor, top_index, git_repo, tmp_project):
        _seed(git_repo, tmp_project, {A_SRC: "class A {}\n", "run.sh": "echo hi\n"})
        executor._build_cmd = "true"
        return git_repo

    @staticmethod
    def _refused(executor, g, calls, n, capsys):
        out = capsys.readouterr().out
        assert len(calls) == n
        s = _head_step2(g)
        assert s["status"] == "error" and "failed_at" in s
        assert s["error_message"].startswith(NO_CHANGE + " ")
        top = json.loads((Path(executor._root) / "phases/index.json").read_text())
        assert top["phases"][0]["status"] == "error"
        assert g("log", "-1", "--format=%s").strip() == f"{SUCCESS_MSG} 실패 기록"
        paths = g("show", "--name-only", "--format=", "HEAD").split()
        assert paths and all(p.startswith("phases/") for p in paths)
        assert f"failed after {n} attempts" in out
        assert "재시도하지 않았다" in out
        return s, out

    def _retried(self, executor, g, calls, capsys):
        out = capsys.readouterr().out
        assert len(calls) == ex.StepExecutor.MAX_RETRIES
        s = _head_step2(g)
        assert s["status"] == "error"
        assert s["error_message"].startswith(f"[{ex.StepExecutor.MAX_RETRIES}회 시도 후 실패] ")
        assert "재시도하지 않았다" not in out
        return s, out

    # --- 거절하는 경우 ---

    def test_error_without_change_is_not_retried(self, executor, repo, capsys):
        calls = _session_acts(executor, [_ok()], "error", error_message="막힘")
        assert _run_step(executor) == 1
        s, _ = self._refused(executor, repo, calls, 1, capsys)
        assert s["error_message"] == f"{NO_CHANGE} 막힘"

    def test_no_status_without_change_is_not_retried(self, executor, repo, capsys):
        calls = []

        def fake_invoke(step, preamble, attempt):  # 상태 파일에 아무것도 쓰지 않는다
            calls.append(preamble)
            return {"exitCode": 0}
        executor._invoke_claude = fake_invoke
        before = executor._index_file.read_bytes()
        assert _step2_now(executor)["status"] == "pending" and before
        assert _run_step(executor) == 1
        s, _ = self._refused(executor, repo, calls, 1, capsys)
        assert s["error_message"] == f"{NO_CHANGE} Step did not update status"

    def test_change_under_phases_only_is_not_retried(self, executor, repo, capsys):
        def act(root):
            (root / "phases/ABC-1234/step2.md").write_text("# Step 2: UI\n\n고쳤다.")
            _write(root, "phases/ABC-1234/note.md", "메모\n")
            subprocess.run(["git", "add", "phases/ABC-1234/step2.md"], cwd=root, check=True)
        calls = _session_acts(executor, [_ok(act)], "error", error_message="막힘")
        assert _run_step(executor) == 1
        self._refused(executor, repo, calls, 1, capsys)

    def test_second_attempt_without_further_change_stops(self, executor, repo, capsys):
        calls = _session_acts(executor, [_ok(lambda r: _write(r, A_SRC, "class A { int x; }\n")), _ok()],
                              "error", error_message="막힘")
        assert _run_step(executor) == 1
        self._refused(executor, repo, calls, 2, capsys)

    def test_untouched_change_from_before_run_is_not_retried(self, executor, repo, tmp_project, capsys):
        _write(tmp_project, A_SRC, "class A { int before; }\n")
        _write(tmp_project, "src/New.java", "class New {}\n")
        calls = _session_acts(executor, [_ok()], "error", error_message="막힘")
        assert _run_step(executor) == 1
        self._refused(executor, repo, calls, 1, capsys)

    # --- 거절하지 않는 경우 ---

    @pytest.mark.parametrize("act", [
        lambda r: _write(r, A_SRC, "class A { int x; }\n"),
        lambda r: _write(r, "src/B.java", "class B {}\n"),
        lambda r: (r / A_SRC).unlink(),
        lambda r: subprocess.run(["git", "mv", A_SRC, "src/main/java/app/Moved.java"], cwd=r, check=True),
        lambda r: os.chmod(r / "run.sh", 0o755),
    ], ids=["modify", "untracked", "delete", "rename", "exec-bit"])
    def test_change_keeps_retry(self, executor, repo, capsys, act):
        flip = []

        def each(root):
            # 시도마다 새 변경을 낸다: 첫 시도는 act, 뒤 시도는 다른 파일을 바꾼다.
            if not flip:
                act(root)
            else:
                _write(root, f"src/Extra{len(flip)}.java", "class E {}\n")
            flip.append(1)
        calls = _session_acts(executor, [_ok(each)], "error", error_message="막힘")
        assert _run_step(executor) == 1
        self._retried(executor, repo, calls, capsys)

    def test_change_to_already_changed_file_keeps_retry(self, executor, repo, tmp_project, capsys):
        _write(tmp_project, A_SRC, "class A { int before; }\n")
        n = []

        def act(root):
            n.append(1)
            _write(root, A_SRC, f"class A {{ int v{len(n)}; }}\n")
        calls = _session_acts(executor, [_ok(act)], "error", error_message="막힘")
        assert _run_step(executor) == 1
        self._retried(executor, repo, calls, capsys)

    def test_build_failure_without_change_keeps_retry(self, executor, repo, capsys):
        calls = _session_acts(executor, [_ok()], "completed", summary="UI")
        executor._build_cmd = "exit 1"
        assert _run_step(executor) == 1
        self._retried(executor, repo, calls, capsys)

    @pytest.mark.parametrize("ret", [{"exitCode": 1}, {}], ids=["exit-1", "no-exit-code"])
    def test_nonzero_or_missing_exit_code_keeps_retry(self, executor, repo, capsys, ret):
        calls = _session_acts(executor, [lambda r: dict(ret)], "pending")
        assert _run_step(executor) == 1
        self._retried(executor, repo, calls, capsys)

    @pytest.mark.parametrize("fail_at", [{0}, {1}, {0, 1}], ids=["before", "after", "both"])
    def test_fingerprint_failure_warns_and_keeps_retry(self, executor, repo, capsys, monkeypatch, fail_at):
        real_run = ex.subprocess.run
        seen = []

        def run(cmd, *a, **kw):
            if ":(exclude)phases" in cmd:
                k = len(seen)
                seen.append(1)
                if k in fail_at:  # 첫 시도의 직전(0)·직후(1) 지문만 실패시킨다
                    return subprocess.CompletedProcess(cmd, 128, b"", b"fatal: boom")
            return real_run(cmd, *a, **kw)
        monkeypatch.setattr(ex.subprocess, "run", run)
        calls = _session_acts(executor, [_ok()], "error", error_message="막힘")
        assert _run_step(executor) == 1
        assert len(calls) == 2  # 첫 시도는 재시도, 둘째 시도는 지문이 둘 다 떠져 거절
        out = capsys.readouterr().out
        assert out.count("WARN: 변경 확인 실패 — ") == len(fail_at)
        assert _head_step2(repo)["error_message"].startswith(NO_CHANGE + " ")

    # --- 부수 효과 ---

    def test_fingerprint_writes_nothing_to_git(self, executor, repo, tmp_project):
        _write(tmp_project, A_SRC, "class A { int x; }\n")
        _write(tmp_project, "src/New.java", "class New {}\n")
        # stat 이 낡은 추적 파일 — 잠금 없이 도는 status 가 아니면 git 이 index 를 새로 쓴다.
        os.utime(tmp_project / "run.sh", (1, 1))
        git = Path(tmp_project) / ".git"

        def snap():
            objs = sum(len(f) for _, _, f in os.walk(git / "objects"))
            return ((git / "index").read_bytes(), objs, repo("rev-parse", "HEAD"),
                    repo("--no-optional-locks", "status", "--porcelain"))
        before = snap()
        assert executor._tree_fingerprint() is not None
        assert snap() == before

    # --- 회귀 ---

    def test_last_attempt_message_keeps_old_head(self, executor, repo, capsys):
        n = []

        def act(root):
            n.append(1)
            _write(root, f"src/T{len(n)}.java", "class T {}\n")
        calls = _session_acts(executor, [_ok(act)], "error", error_message="막힘")
        assert _run_step(executor) == 1
        s, _ = self._retried(executor, repo, calls, capsys)
        assert s["error_message"] == f"[{ex.StepExecutor.MAX_RETRIES}회 시도 후 실패] 막힘"

    def test_no_change_on_last_attempt_keeps_old_head(self, executor, repo, capsys):
        n = []

        def act(root):
            n.append(1)
            if len(n) < ex.StepExecutor.MAX_RETRIES:  # 마지막 시도만 아무것도 바꾸지 않는다
                _write(root, f"src/T{len(n)}.java", "class T {}\n")
        calls = _session_acts(executor, [_ok(act)], "error", error_message="막힘")
        assert _run_step(executor) == 1
        s, _ = self._retried(executor, repo, calls, capsys)
        assert s["error_message"] == f"[{ex.StepExecutor.MAX_RETRIES}회 시도 후 실패] 막힘"

    # --- 검수 보강 ---

    def test_fifo_in_place_of_tracked_file_does_not_hang(self, executor, repo, tmp_project):
        import threading
        p = tmp_project / "run.sh"
        p.unlink()
        os.mkfifo(p)
        res = []
        t = threading.Thread(target=lambda: res.append(executor._tree_fingerprint()), daemon=True)
        t.start()
        t.join(10)
        hung = t.is_alive()
        if hung:  # 멈춘 읽기를 풀어 준다(쓰는 쪽을 열었다 닫으면 읽기가 EOF 로 끝난다)
            os.close(os.open(p, os.O_WRONLY | os.O_NONBLOCK))
            t.join(10)
        assert not hung
        assert res and res[0] is not None

    def test_assume_unchanged_file_edit_keeps_retry(self, executor, repo, capsys):
        repo("update-index", "--assume-unchanged", A_SRC)
        n = []

        def act(root):
            n.append(1)
            _write(root, A_SRC, f"class A {{ int v{len(n)}; }}\n")
        calls = _session_acts(executor, [_ok(act)], "error", error_message="막힘")
        assert repo("status", "--porcelain") == ""
        assert _run_step(executor) == 1
        self._retried(executor, repo, calls, capsys)

    def test_rename_record_hashes_both_paths_and_next_record(self, executor, repo, tmp_project, monkeypatch):
        _seed(repo, tmp_project, {"src/a b.java": "class AB {}\n", "src/z z.java": "class Z {}\n"})
        repo("mv", "src/a b.java", "src/c d.java")
        _write(tmp_project, "src/z z.java", "class Z { int x; }\n")
        assert repo("status", "--porcelain=v1", "-z").startswith("R  src/c d.java\0src/a b.java\0")
        log = []

        class Rec:
            def __init__(self, data=b""):
                pass

            def update(self, b):
                log.append(bytes(b))

            def digest(self):
                return b"d"

            def hexdigest(self):
                return "h"
        import types
        monkeypatch.setattr(ex, "hashlib", types.SimpleNamespace(sha256=Rec))
        assert executor._tree_fingerprint() == "h"
        i = log.index(b"R \0")
        assert log[i + 1] == b"src/c d.java\0"
        j = log.index(b"src/a b.java\0", i)
        assert log[j + 1:j + 3] == [b"0", b"\0"]  # 원래 경로는 작업 트리에 없다
        k = log.index(b" M\0", j)
        assert k == j + 3 and log[k + 1] == b"src/z z.java\0"

    def test_file_read_error_warns_and_keeps_retry(self, executor, repo, tmp_project, capsys, monkeypatch):
        import builtins
        _write(tmp_project, A_SRC, "class A { int before; }\n")
        real_open = builtins.open

        def bad_open(f, *a, **kw):
            if os.fsdecode(f).endswith(A_SRC):
                raise PermissionError("읽기 거부")
            return real_open(f, *a, **kw)
        monkeypatch.setattr(ex, "open", bad_open, raising=False)
        calls = _session_acts(executor, [_ok()], "error", error_message="막힘")
        assert _run_step(executor) == 1
        out = capsys.readouterr().out
        assert len(calls) == ex.StepExecutor.MAX_RETRIES
        assert out.count("WARN: 변경 확인 실패 — PermissionError: 읽기 거부") == 2 * ex.StepExecutor.MAX_RETRIES
        assert _head_step2(repo)["error_message"].startswith(f"[{ex.StepExecutor.MAX_RETRIES}회 시도 후 실패] ")

    def test_ls_files_failure_warns_and_keeps_retry(self, executor, repo, capsys, monkeypatch):
        real_run = ex.subprocess.run

        def run(cmd, *a, **kw):
            if "ls-files" in cmd and ":(exclude)phases" in cmd:
                return subprocess.CompletedProcess(cmd, 128, b"", b"fatal: boom")
            return real_run(cmd, *a, **kw)
        monkeypatch.setattr(ex.subprocess, "run", run)
        calls = _session_acts(executor, [_ok()], "error", error_message="막힘")
        assert _run_step(executor) == 1
        assert len(calls) == ex.StepExecutor.MAX_RETRIES
        assert capsys.readouterr().out.count("WARN: 변경 확인 실패 — RuntimeError: git ls-files: fatal: boom") \
            == 2 * ex.StepExecutor.MAX_RETRIES


# ---------------------------------------------------------------------------
# 완료 경로의 git 실패에서 멈춘다
# ---------------------------------------------------------------------------

IDX_REL = "phases/ABC-1234/index.json"


def _pre_commit(root, body):
    p = Path(root) / ".git/hooks/pre-commit"
    p.write_text("#!/bin/sh\n" + body)
    p.chmod(0o755)


ALWAYS_NO = 'echo "훅이 거부함" >&2\nexit 1\n'
PHASES_NO = ('if git diff --cached --name-only | grep -q "^phases/"; then\n'
             '  echo "훅이 phases 를 거부함" >&2\n  exit 1\nfi\nexit 0\n')


def _inject_git(executor, pred, nth=1):
    """executor._run_git 대역: pred 에 맞는 nth 번째 호출만 실패시키고, 모든 호출을 기록한다."""
    real = executor._run_git
    log, hit = [], []

    def run(*args):
        log.append(args)
        if pred(args):
            hit.append(len(log) - 1)
            if len(hit) == nth:
                return subprocess.CompletedProcess(["git", *args], 128, "", "fatal: 주입한 실패")
        return real(*args)
    executor._run_git = run
    return log, hit


def _commits_after(log, hit, nth=1):
    return [a for a in log[hit[nth - 1] + 1:] if a[0] == "commit"]


class TestCompletionGitFailureStops:
    """빌드를 통과한 step 의 stage·커밋, phase 완료 커밋이 실패하면 ERROR 와 exit 1 로 멈춘다."""

    @pytest.fixture
    def repo(self, executor, top_index, tmp_project, monkeypatch):
        # 앞 step 은 검증까지 끝난 것으로 두고(completed_at), 실제 pending 인 step 2·3 을 둔다.
        idx = json.loads(executor._index_file.read_text())
        for s in idx["steps"][:2]:
            s["completed_at"] = "2026-01-01T00:00:00+09:00"
        idx["steps"].append({"step": 3, "name": "api", "status": "pending"})
        executor._index_file.write_text(json.dumps(idx, ensure_ascii=False))
        executor._total = 4
        executor._build_cmd = "true"
        return _git_init(tmp_project, monkeypatch, ".")

    @staticmethod
    def _sessions(executor, change=True):
        n = []

        def act(root):
            n.append(1)
            if change:
                _write(root, f"src/S{len(n)}.java", "class S {}\n")
        return _session_acts(executor, [act], "completed", summary="요약")

    @staticmethod
    def _go(executor, check_tree=False):
        try:
            if check_tree:
                executor._check_clean_tree()
            executor._execute_all_steps("")
            executor._finalize()
        except SystemExit as e:
            return e.code
        return 0

    @staticmethod
    def _disk(executor, num):
        return next(s for s in json.loads(executor._index_file.read_text())["steps"] if s["step"] == num)

    @staticmethod
    def _subjects(g):
        return g("log", "--format=%s").splitlines()

    def _stopped_at_step2(self, executor, g, calls, out):
        assert len(calls) == 1  # step 3 의 세션은 뜨지 않았다
        assert "ERROR: " in out
        s = self._disk(executor, 2)
        assert s["status"] == "completed" and "completed_at" in s
        assert self._disk(executor, 3)["status"] == "pending"
        assert "Phase 'ABC-1234' completed!" not in out and "All steps completed!" not in out

    # --- 멈추는 경우 ---

    def test_code_commit_failure_stops(self, executor, repo, tmp_project, capsys):
        _pre_commit(tmp_project, ALWAYS_NO)
        _write(tmp_project, "phases/ABC-1234/step3.md", "# Step 3: API\n")  # 아직 커밋되지 않은 step 파일
        calls = self._sessions(executor)
        assert self._go(executor) == 1
        out = capsys.readouterr().out
        self._stopped_at_step2(executor, repo, calls, out)
        assert "ERROR: 코드 커밋 실패" in out and "훅이 거부함" in out
        assert "[ABC-1234] step 2 ui" in out  # 쓰려던 커밋 메시지
        assert "WARN" not in out
        assert not any("step 2" in x for x in self._subjects(repo))
        assert "src/S1.java" in repo("status", "--porcelain", "--untracked-files=all")
        assert "변경을 버리지 마라" in out and "step*-output.json" in out
        # 코드와 새 step 파일은 staged, phase index 는 unstaged 로 남는다.
        staged = repo("diff", "--cached", "--name-only").split()
        assert "src/S1.java" in staged and "phases/ABC-1234/step3.md" in staged and IDX_REL not in staged
        assert IDX_REL in repo("diff", "--name-only").split()
        assert "남은 변경을 모두 직접 커밋한 다음 다시 실행하라" in out
        assert "아직 커밋되지 않은 step 파일" in out and "코드 커밋이 이미 됐으면 남은 것만" in out
        assert "git diff --cached --name-only" in out
        assert "git reset -q HEAD -- ':(glob)phases/**/step*-output.json'" in out

    def test_housekeeping_commit_failure_stops(self, executor, repo, tmp_project, capsys):
        _pre_commit(tmp_project, PHASES_NO)
        calls = self._sessions(executor)
        assert self._go(executor) == 1
        out = capsys.readouterr().out
        self._stopped_at_step2(executor, repo, calls, out)
        assert "ERROR: 산출물 기록 커밋 실패" in out and "훅이 phases 를 거부함" in out
        assert self._subjects(repo)[0] == "[ABC-1234] step 2 ui"
        assert IDX_REL in repo("diff", "--cached", "--name-only").split()  # 상태 파일은 staged 로 남는다

    def test_staged_output_file_can_be_unstaged_with_shown_command(self, executor, repo, tmp_project, capsys):
        out_rel = "phases/ABC-1234/step2-output.json"

        def act(root):
            _write(root, "src/S1.java", "class S {}\n")
            _write(root, out_rel, "{}\n")
            subprocess.run(["git", "add", out_rel], cwd=root, check=True)  # 세션이 출력 파일을 미리 stage
        _session_acts(executor, [act], "completed", summary="요약")
        _inject_git(executor, lambda a: a[:2] == ("add", "-A"))
        assert self._go(executor) == 1
        out = capsys.readouterr().out
        assert out_rel in repo("diff", "--cached", "--name-only").split()
        cmd = next(line for line in out.splitlines() if "git reset -q HEAD --" in line)
        cmd = cmd[cmd.index("`git reset") + 1:]
        cmd = cmd[:cmd.index("`")]
        subprocess.run(cmd, shell=True, cwd=tmp_project, check=True)
        assert out_rel not in repo("diff", "--cached", "--name-only").split()
        assert (tmp_project / out_rel).exists()

    @pytest.mark.parametrize("pred,nth,what", [
        (lambda a: a[:2] == ("add", "-A"), 1, "git add"),
        (lambda a: a[:2] == ("add", "-A"), 2, "git add"),
        (lambda a: a[0] == "reset" and "-q" in a, 1, "git reset"),
        (lambda a: a == ("reset", "HEAD", "--", IDX_REL), 1, "git reset"),
        (lambda a: a == ("diff", "--cached", "--quiet"), 1, "git diff"),
        (lambda a: a == ("diff", "--cached", "--quiet"), 2, "git diff"),
    ], ids=["add-before-code", "add-before-record", "reset-outputs", "reset-index", "diff-code", "diff-record"])
    def test_step_git_failure_stops(self, executor, repo, capsys, pred, nth, what):
        calls = self._sessions(executor)
        log, hit = _inject_git(executor, pred, nth)
        assert self._go(executor) == 1
        out = capsys.readouterr().out
        self._stopped_at_step2(executor, repo, calls, out)
        assert f"ERROR: " in out and what in out and "fatal: 주입한 실패" in out
        assert _commits_after(log, hit, nth) == []
        code_commit = "[ABC-1234] step 2 ui" in self._subjects(repo)
        assert code_commit == (nth == 2)  # 산출물 기록 전 실패만 코드 커밋이 남는다

    @pytest.mark.parametrize("pred", [
        lambda a: a[:2] == ("add", "-A"),
        lambda a: a[0] == "reset" and "-q" in a,
        lambda a: a == ("diff", "--cached", "--quiet"),
    ], ids=["add", "reset-outputs", "diff"])
    def test_finalize_git_failure_stops(self, executor, repo, capsys, pred):
        self._sessions(executor)
        executor._execute_all_steps("")
        log, hit = _inject_git(executor, pred)
        with pytest.raises(SystemExit) as e:
            executor._finalize()
        assert e.value.code == 1
        out = capsys.readouterr().out
        assert "ERROR: " in out and "fatal: 주입한 실패" in out
        assert "phase 완료 기록" in out and "Phase 'ABC-1234' completed!" not in out
        assert _commits_after(log, hit) == []

    def test_phase_done_commit_failure_stops_then_rerun_commits(self, executor, repo, tmp_project, capsys):
        calls = self._sessions(executor)
        executor._execute_all_steps("")
        _pre_commit(tmp_project, ALWAYS_NO)
        with pytest.raises(SystemExit) as e:
            executor._finalize()
        assert e.value.code == 1
        out = capsys.readouterr().out
        assert "ERROR: phase 완료 커밋 실패" in out and "훅이 거부함" in out
        assert "[ABC-1234] phase 완료" in out
        assert "Phase 'ABC-1234' completed!" not in out
        assert "[ABC-1234] phase 완료" not in self._subjects(repo)
        assert "completed_at" in json.loads(executor._index_file.read_text())
        assert "phase 완료 기록(completed_at)이 파일에는 적혔지만 커밋되지 않았다" in out
        top_file = json.loads((tmp_project / "phases/index.json").read_text())["phases"][0]
        top_head = json.loads(repo("show", "HEAD:phases/index.json"))["phases"][0]
        assert top_file["status"] == "completed" and top_head["status"] != "completed"
        # 원인을 치우고 다시 실행하면 세션 없이 완료 기록을 커밋한다.
        (tmp_project / ".git/hooks/pre-commit").unlink()
        assert self._go(executor, check_tree=True) == 0
        assert len(calls) == 2
        assert self._subjects(repo)[0] == "[ABC-1234] phase 완료"
        assert repo("status", "--porcelain") == ""
        assert "Phase 'ABC-1234' completed!" in capsys.readouterr().out

    # --- 다시 실행 ---

    def test_rerun_after_code_commit_failure_skips_step(self, executor, repo, tmp_project):
        _pre_commit(tmp_project, ALWAYS_NO)
        calls = self._sessions(executor)
        assert self._go(executor) == 1
        (tmp_project / ".git/hooks/pre-commit").unlink()
        repo("add", "-A", "--", ".", ":(exclude,glob)phases/*/step*-output.json")
        repo("commit", "-q", "-m", "손으로 커밋")
        assert self._go(executor, check_tree=True) == 0
        assert len(calls) == 2  # step 2 는 다시 돌지 않았다
        assert self._disk(executor, 3)["status"] == "completed"
        assert self._subjects(repo)[:3] == ["[ABC-1234] phase 완료", "[ABC-1234] step 3 산출물 기록",
                                            "[ABC-1234] step 3 api"]

    def test_rerun_with_only_state_uncommitted(self, executor, repo, tmp_project):
        _pre_commit(tmp_project, PHASES_NO)
        calls = self._sessions(executor)
        assert self._go(executor) == 1
        (tmp_project / ".git/hooks/pre-commit").unlink()
        # 사용자가 커밋하지 않고 다시 실행: phases/ 아래만 남아 실행 전 확인을 통과한다.
        assert self._go(executor, check_tree=True) == 0
        assert len(calls) == 2
        # step 2 의 completed 는 step 3 의 산출물 기록 커밋에 처음 들어간다.
        first = None
        for h in repo("log", "--reverse", "--format=%H").split():
            idx = json.loads(repo("show", f"{h}:{IDX_REL}"))
            if idx["steps"][2]["status"] == "completed":
                first = repo("log", "-1", "--format=%s", h).strip()
                break
        assert first == "[ABC-1234] step 3 산출물 기록"

    # --- 정상 경계 ---

    def test_no_output_file_step_does_not_stop(self, executor, repo, capsys):
        self._sessions(executor)
        assert self._go(executor) == 0
        assert not list(executor._phase_dir.glob("step*-output.json"))
        assert "ERROR" not in capsys.readouterr().out
        assert repo("status", "--porcelain") == ""

    def test_state_only_step_does_not_stop(self, executor, repo, capsys):
        self._sessions(executor, change=False)
        assert self._go(executor) == 0
        subj = self._subjects(repo)
        assert "[ABC-1234] step 2 ui" not in subj and "[ABC-1234] step 2 산출물 기록" in subj
        assert "ERROR" not in capsys.readouterr().out

    def test_reset_without_match_succeeds_on_real_git(self, executor, repo):
        assert executor._run_git("reset", "-q", "HEAD", "--", ":(glob)phases/*/step*-output.json").returncode == 0
        assert executor._run_git("reset", "HEAD", "--", "phases/없는/index.json").returncode == 0

    def test_repo_without_commits_stops_at_branch_check(self, executor, tmp_project, monkeypatch, capsys):
        for k, v in {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}.items():
            monkeypatch.setenv(k, v)
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp_project, check=True)
        with pytest.raises(SystemExit) as e:
            executor._checkout_branch()
        assert e.value.code == 1
        assert "ERROR: git을 사용할 수 없거나 git repo가 아닙니다." in capsys.readouterr().out

    # --- 회귀: error·blocked 기록 커밋 실패는 기존대로 WARN ---

    @pytest.mark.parametrize("status,extra,code", [
        ("blocked", {"blocked_reason": "API 키"}, 2),
        ("error", {"error_message": "막힘"}, 1),
    ])
    def test_state_commit_failure_still_warns(self, executor, repo, tmp_project, capsys, status, extra, code):
        _pre_commit(tmp_project, ALWAYS_NO)
        _session_acts(executor, [lambda r: _write(r, "src/X.java", "x\n")], status, **extra)
        assert self._go(executor) == code
        out = capsys.readouterr().out
        assert "WARN: 상태 커밋 실패: 훅이 거부함" in out and "ERROR: " not in out


class TestLineBufferedStdout:
    """stdout 이 파이프여도 세션 뒤·빌드 전에 찍은 줄이 빌드가 도는 동안 나온다."""

    def test_lines_before_build_arrive_while_build_runs(self, tmp_path):
        import queue
        import shutil
        import threading

        root, marks = tmp_path / "proj", tmp_path / "marks"
        marks.mkdir()
        started, release = marks / "build-started", marks / "release"
        (root / "scripts").mkdir(parents=True)
        shutil.copy(Path(ex.__file__), root / "scripts" / "execute.py")
        (root / "docs").mkdir()
        (root / "docs" / "arch.md").write_text("# Arch\n")
        # 빌드는 표시 파일을 남기고, 시험이 release 를 만들 때까지 기다린다(상한 15초).
        (root / "hold.sh").write_text(
            'touch "$HOLD_DIR/build-started"\n'
            'i=0; while [ ! -f "$HOLD_DIR/release" ] && [ $i -lt 750 ]; do sleep 0.02; i=$((i+1)); done\n'
            '[ -f "$HOLD_DIR/release" ]\n')  # release 없이 상한에 닿으면 빌드 실패 — 끝난 뒤 읽은 줄을 early 로 보지 않게.
        (root / "CLAUDE.md").write_text("# Rules\n")
        (root / ".claude").mkdir()
        (root / ".claude" / "harness.json").write_text(json.dumps({"commands": {"build": "sh hold.sh"}}))
        pdir = root / "phases" / "p"
        pdir.mkdir(parents=True)
        (pdir / "index.json").write_text(json.dumps({"project": "T", "phase": "p", "steps": [
            {"step": 0, "name": "first", "status": "pending"}]}))
        (pdir / "step0.md").write_text("# Step 0\n")

        # 가짜 세션: step 을 completed 로 적고 권한 거부 1건을 낸다 — 빌드 전에 「⚠ 권한 거부」 줄이 찍힌다.
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        fake = bin_dir / "claude"
        fake.write_text(textwrap.dedent(f"""\
            #!{sys.executable}
            import json, os
            p = os.path.join("phases", "p", "index.json")
            idx = json.load(open(p))
            idx["steps"][0]["status"] = "completed"
            idx["steps"][0]["summary"] = "done"
            json.dump(idx, open(p, "w"))
            print(json.dumps({{"permission_denials": [
                {{"tool_name": "Bash", "tool_input": {{"command": "make clean"}}}}]}}))
            """))
        fake.chmod(0o755)

        env = dict(os.environ)
        # git 훅 안에서 돌려도 임시 저장소 밖을 건드리지 않게 저장소를 가리키는 git 변수를 지운다.
        for k in ("PYTHONUNBUFFERED", "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
                  "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE"):
            env.pop(k, None)
        env.update({
            "PATH": f"{bin_dir}{os.pathsep}{env['PATH']}", "HOLD_DIR": str(marks),
            "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
        })
        for args in (["init", "-q", "-b", "main"], ["add", "."], ["commit", "-q", "-m", "init"]):
            subprocess.run(["git", *args], cwd=root, env=env, check=True, capture_output=True)

        proc = subprocess.Popen([sys.executable, str(root / "scripts" / "execute.py"), "p"],
                                cwd=root, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        lines = queue.Queue()
        reader = threading.Thread(target=lambda: [lines.put(l) for l in proc.stdout], daemon=True)
        reader.start()
        seen = []

        def read_so_far(text):
            while not lines.empty():
                seen.append(lines.get())
            return any(text in l for l in seen)

        try:
            assert _wait_until(started.exists, 10), "빌드가 시작되지 않았다"
            early = _wait_until(lambda: read_so_far("⚠ 권한 거부 1건"), 3)
        finally:
            release.touch()
            try:
                code = proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
                raise
            finally:
                reader.join(timeout=5)
        read_so_far("")
        out = "".join(seen)
        assert code == 0, out
        assert "✓ Step 0: first" in out
        assert early, "빌드 전에 찍은 줄이 프로세스 종료 전에 오지 않았다:\n" + out


    def test_closed_stdout_does_not_crash(self):
        # stdout 을 닫고 실행하면 sys.stdout 이 None 이다 — 줄 단위 버퍼링 설정이 그 때문에 죽지 않는다.
        r = subprocess.run(["sh", "-c", 'exec "$0" "$1" no-such-phase 1>&-', sys.executable, ex.__file__],
                           stdin=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, timeout=30)
        assert "AttributeError" not in r.stderr, r.stderr
        assert r.returncode == 1, r.stderr  # 없는 phase 의 기존 오류 종료



class TestStartOnRunBranch:
    """전환한 브랜치의 step 수가 머리 줄과 다르면 한 줄 더 찍고, 새 브랜치는 시작 전 검사를 모두 통과한 뒤에만 만든다."""

    BRANCH = "feature/ABC-1234"

    @staticmethod
    def _repo(tmp_project, monkeypatch, build="true", **fields):
        TestHarnessJsonBuildCommand._write_json(tmp_project, TestHarnessJsonBuildCommand._spec(build=build, **fields))
        return _git_init(tmp_project, monkeypatch, ".")

    @staticmethod
    def _run(executor):
        executor._execute_all_steps = lambda *a: None
        executor._finalize = lambda: None
        try:
            executor.run()
        except SystemExit as e:
            return e.code
        return 0

    @staticmethod
    def _block_step2(executor):
        idx = json.loads(executor._index_file.read_text())
        idx["steps"][2].update(status="blocked", blocked_reason="API 키")
        executor._index_file.write_text(json.dumps(idx, ensure_ascii=False))

    def _no_branch(self, g):
        assert g("branch", "--list", self.BRANCH) == ""
        assert g("rev-parse", "--abbrev-ref", "HEAD").strip() == "main"

    # --- 1건: 전환 뒤 step 수 ---

    def test_steps_line_when_branch_index_differs(self, executor, tmp_project, monkeypatch, capsys):
        g = self._repo(tmp_project, monkeypatch)
        g("checkout", "-q", "-b", self.BRANCH)
        idx = json.loads(executor._index_file.read_text())
        idx["steps"].append({"step": 3, "name": "api", "status": "pending"})
        executor._index_file.write_text(json.dumps(idx, ensure_ascii=False))
        g("commit", "-qam", "4 steps")
        g("checkout", "-q", "main")  # 전환 전 index 는 3개, 전환 뒤 4개
        assert self._run(executor) == 0
        out = capsys.readouterr().out
        assert "| Steps: 3\n" in out
        line = f"  Steps: 4 (브랜치 {self.BRANCH} 의 index 기준)\n"
        assert out.count(line) == 1, out
        assert out.index(f"Branch: {self.BRANCH}") < out.index(line)
        assert executor._total == 4

    def test_no_steps_line_when_same(self, executor, tmp_project, monkeypatch, capsys):
        g = self._repo(tmp_project, monkeypatch)
        g("branch", self.BRANCH)
        assert self._run(executor) == 0
        out = capsys.readouterr().out
        assert f"Branch: {self.BRANCH}" in out and "의 index 기준" not in out
        assert executor._total == 3

    # --- 2건: 새 브랜치는 시작 전 검사 뒤에 만든다 ---

    def test_new_branch_no_spec_file_stops_without_branch(self, executor, tmp_project, monkeypatch, capsys):  # (가)
        _write(tmp_project, "CLAUDE.md", _commands_md(["true", "true", "true", "true"]))  # 채워진 옛 블록은 쓰지 않는다
        g = _git_init(tmp_project, monkeypatch, ".")
        assert self._run(executor) == 1
        out = capsys.readouterr().out
        assert MISSING_SPEC_OUT in out
        assert "Branch:" not in out
        self._no_branch(g)

    def test_new_branch_blocked_stops_without_branch(self, executor, tmp_project, monkeypatch, capsys):  # (나)
        self._block_step2(executor)
        g = self._repo(tmp_project, monkeypatch)
        assert self._run(executor) == 2
        out = capsys.readouterr().out
        assert "⏸ Step 2 (ui) blocked." in out and "Branch:" not in out
        self._no_branch(g)

    def test_new_branch_blocked_wins_over_unverified(self, executor, tmp_project, monkeypatch, capsys):  # (다)
        self._block_step2(executor)
        g = self._repo(tmp_project, monkeypatch, build_status="unverified")
        assert self._run(executor) == 2
        out = capsys.readouterr().out
        assert "⏸ Step 2 (ui) blocked." in out and "빌드 커맨드를 쓸 수 없다" not in out
        self._no_branch(g)

    def test_existing_branch_checked_after_switch(self, executor, tmp_project, monkeypatch, capsys):  # (라)
        g = self._repo(tmp_project, monkeypatch)
        g("checkout", "-q", "-b", self.BRANCH)
        TestHarnessJsonBuildCommand._write_json(tmp_project, TestHarnessJsonBuildCommand._spec(build_status="unverified"))
        g("commit", "-qam", "unverified on branch")
        g("checkout", "-q", "main")
        assert self._run(executor) == 1
        out = capsys.readouterr().out
        assert out.index(f"Branch: {self.BRANCH}") < out.index("ERROR: .claude/harness.json 빌드 커맨드를 쓸 수 없다")
        assert g("rev-parse", "--abbrev-ref", "HEAD").strip() == self.BRANCH

    def test_existing_branch_without_spec_file_stops(self, executor, tmp_project, monkeypatch, capsys):
        # 기본 브랜치에는 파일이 있고, 전환할 실행 브랜치에서는 지웠다 — 채워진 옛 블록만 남아 있어도 쓰지 않는다.
        g = self._repo(tmp_project, monkeypatch)
        g("checkout", "-q", "-b", self.BRANCH)
        g("rm", "-q", ".claude/harness.json")
        _write(tmp_project, "CLAUDE.md", _commands_md(["true", "true", "true", "true"]))
        g("commit", "-qam", "spec file removed on branch")
        g("checkout", "-q", "main")
        assert (tmp_project / ".claude" / "harness.json").is_file()
        assert self._run(executor) == 1
        out = capsys.readouterr().out
        assert MISSING_SPEC_OUT in out
        assert out.index(f"Branch: {self.BRANCH}") < out.index(MISSING_SPEC_OUT)
        assert g("rev-parse", "--abbrev-ref", "HEAD").strip() == self.BRANCH

    def test_new_branch_created_after_checks_warn_once(self, executor, tmp_project, monkeypatch, capsys):  # (마)
        g = self._repo(tmp_project, monkeypatch, build_status="no-tests")
        assert self._run(executor) == 0
        out = capsys.readouterr().out
        assert out.count("WARN: .claude/harness.json 의 build_status 가 `no-tests` 다") == 1, out
        assert f"Branch: {self.BRANCH}" in out
        assert g("rev-parse", "--abbrev-ref", "HEAD").strip() == self.BRANCH
        assert executor._build_cmd == "true"

    # --- 같은 이름의 태그 ---

    def test_tag_only_creates_branch_from_head(self, executor, tmp_project, monkeypatch, capsys):
        g = self._repo(tmp_project, monkeypatch)
        g("tag", self.BRANCH)
        g("commit", "-q", "--allow-empty", "-m", "after tag")
        head = g("rev-parse", "HEAD").strip()
        assert self._run(executor) == 0
        assert f"Branch: {self.BRANCH}" in capsys.readouterr().out
        assert g("symbolic-ref", "-q", "HEAD").strip() == f"refs/heads/{self.BRANCH}"  # detached 아님
        assert g("rev-parse", "HEAD").strip() == head  # 태그 커밋이 아니라 현재 HEAD 에서 땄다

    def test_tag_and_branch_switches_to_branch(self, executor, tmp_project, monkeypatch, capsys):
        g = self._repo(tmp_project, monkeypatch)
        g("branch", self.BRANCH)
        branch_head = g("rev-parse", "HEAD").strip()
        g("commit", "-q", "--allow-empty", "-m", "after branch")
        g("tag", self.BRANCH)  # 태그는 브랜치와 다른 커밋을 가리킨다
        assert self._run(executor) == 0
        assert f"Branch: {self.BRANCH}" in capsys.readouterr().out
        assert g("symbolic-ref", "-q", "HEAD").strip() == f"refs/heads/{self.BRANCH}"
        assert g("rev-parse", "HEAD").strip() == branch_head


class TestSummaryMarksWarned:
    """completed 로 끝난 step 의 summary 에 `막다른 길:`·`미확인:` 이 있으면 완료 줄 바로 위에 한 줄씩 올린다."""

    @pytest.fixture(autouse=True)
    def _indicator_measures_42s(self, monkeypatch):
        import types

        @contextlib.contextmanager
        def fake(label):
            yield types.SimpleNamespace(elapsed=42.0)

        monkeypatch.setattr(ex, "progress_indicator", fake)

    @staticmethod
    def _complete(executor, capsys, summary, build="true"):
        _session_does(executor, "completed", summary=summary)
        executor._commit_step = lambda *a: print("  Commit: ui")
        executor._build_cmd = build
        assert executor._execute_single_step({"step": 2, "name": "ui"}, "") is True
        out = capsys.readouterr().out
        assert out.count("✓ Step 2: ui [42s]\n") == 1
        return out

    @staticmethod
    def _warned(out):
        """완료 줄 바로 위에 이어진 ⚠ 막다른 길·미확인 줄들."""
        lines = out.splitlines()
        i = lines.index("  ✓ Step 2: ui [42s]")
        warned = []
        while i > 0 and lines[i - 1].startswith(("  ⚠ 막다른 길:", "  ⚠ 미확인:")):
            i -= 1
            warned.insert(0, lines[i])
        return warned

    def test_dead_end(self, executor, capsys):
        out = self._complete(executor, capsys, "패턴 추가. 막다른 길: python 변환 — 권한 거부, LF 그대로다")
        assert self._warned(out) == ["  ⚠ 막다른 길: python 변환 — 권한 거부, LF 그대로다"]

    def test_unverified(self, executor, capsys):
        out = self._complete(executor, capsys, "UI 완료. 미확인: 실제 브라우저 표시")
        assert self._warned(out) == ["  ⚠ 미확인: 실제 브라우저 표시"]

    def test_both_in_written_order(self, executor, capsys):
        out = self._complete(executor, capsys, "UI 완료. 막다른 길: sed 치환 — 줄끝 깨짐. 미확인: 실제 브라우저 표시")
        assert self._warned(out) == ["  ⚠ 막다른 길: sed 치환 — 줄끝 깨짐.", "  ⚠ 미확인: 실제 브라우저 표시"]

    def test_unverified_none_shown_as_written(self, executor, capsys):
        out = self._complete(executor, capsys, "UI 완료. 미확인: 없음")
        assert self._warned(out) == ["  ⚠ 미확인: 없음"]

    def test_no_marks_no_line(self, executor, capsys):
        out = self._complete(executor, capsys, "UI 완료")
        assert "⚠" not in out

    def test_word_without_colon_not_warned(self, executor, capsys):
        out = self._complete(executor, capsys, "막다른 길 없이 한 번에 끝남. 미확인 항목 없음")
        assert "⚠" not in out

    def test_newlines_joined(self, executor, capsys):
        out = self._complete(executor, capsys, "UI 완료.\n막다른 길: sed 치환\n— 줄끝 깨짐\n미확인: 표시")
        assert self._warned(out) == ["  ⚠ 막다른 길: sed 치환 — 줄끝 깨짐", "  ⚠ 미확인: 표시"]

    def test_completed_after_retry_once(self, executor, capsys, tmp_project):
        out = self._complete(executor, capsys, "UI 완료. 미확인: 표시",
                             build="test -f marker || { touch marker; exit 1; }")
        assert "↻ Step 2: retry 1/" in out
        assert out.count("⚠ 미확인: 표시") == 1
        assert self._warned(out) == ["  ⚠ 미확인: 표시"]

    def test_blocked_not_warned(self, executor, capsys):
        _session_does(executor, "blocked", blocked_reason="키 없음. 미확인: 인증", summary="미확인: 인증")
        executor._commit_state = MagicMock()
        assert _run_step(executor) == 2
        assert "⚠ 미확인" not in capsys.readouterr().out

    def test_state_unchanged(self, executor, capsys):
        summary = "UI 완료. 미확인: 표시"
        self._complete(executor, capsys, summary)
        s = json.loads(executor._index_file.read_text())["steps"][2]
        assert s["summary"] == summary
        assert s["status"] == "completed"


class TestBuildCommandInPrompt:
    """step 프롬프트가 실행기가 다시 돌릴 빌드 커맨드를 프로젝트 규칙 전문보다 앞에 한 번 보인다."""

    ITEM = '이 step이 "completed"로 끝나면 실행기가 이 커맨드를 프로젝트 루트에서 다시 돌려 통과해야 완료로 확정한다: '

    def test_item_once_on_first_and_retry(self, executor):
        calls = _session_does(executor, "completed", summary="UI")
        executor._commit_step = MagicMock()
        executor._build_cmd = "test -f marker || { touch marker; exit 1; }"
        assert executor._execute_single_step({"step": 2, "name": "ui"}, "") is True
        assert len(calls) == 2  # 첫 시도 빌드 실패 → 재시도
        item = self.ITEM + "`test -f marker || { touch marker; exit 1; }`\n"
        assert [p.count(item) for p in calls] == [1, 1]
        assert [p.count(self.ITEM) for p in calls] == [1, 1]

    def test_tail_comment_kept(self, executor):
        executor._build_cmd = "./gradlew build  # 테스트 미실행"
        pre = executor._build_preamble("", "")
        assert pre.count(self.ITEM + "`./gradlew build  # 테스트 미실행`\n") == 1

    def test_before_long_project_rules(self, executor, tmp_project):
        body = "".join(f"규칙 {i}\n" for i in range(300))
        (tmp_project / "CLAUDE.md").write_text("# 프로젝트\n\n" + body)
        with patch.object(ex, "ROOT", tmp_project):
            guardrails = executor._load_guardrails()
        pre = executor._build_preamble(guardrails, "")
        assert "규칙 299" in pre
        assert pre.index(self.ITEM) < pre.index("## 프로젝트 규칙 (CLAUDE.md)")


class TestHarnessJsonBuildCommand:
    """.claude/harness.json 의 commands.build·build_status 만 쓴다. 잘못돼도 CLAUDE.md 블록으로 넘어가지 않는다."""

    NAME = ".claude/harness.json"

    @staticmethod
    def _write_json(tmp_project, data):
        p = tmp_project / ".claude" / "harness.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False), encoding="utf-8")

    @staticmethod
    def _spec(build="./gradlew build", **extra):
        d = {"commands": {"run": "./gradlew bootRun", "build": build, "test": "./gradlew test",
                          "compile": "./gradlew -q compileJava compileTestJava"},
             "build_status": "verified", "compile_status": "verified"}
        d.update(extra)
        return d

    def _exits(self, executor, capsys):
        with pytest.raises(SystemExit) as e:
            executor._load_build_command()
        assert e.value.code == 1
        out = capsys.readouterr().out
        assert f"ERROR: {self.NAME} 빌드 커맨드를 쓸 수 없다 — " in out, out
        return out

    # --- 정상 ---

    def test_file_value_without_claude_md_section(self, executor, tmp_project, capsys):
        (tmp_project / "CLAUDE.md").write_text("# Rules\n")  # `## 명령어` 절 없음
        self._write_json(tmp_project, self._spec())
        assert executor._load_build_command() == "./gradlew build"
        assert capsys.readouterr().out == ""

    def test_file_value_with_placeholder_block(self, executor, tmp_project):
        (tmp_project / "CLAUDE.md").write_text(_commands_md(["{실행}", "{빌드}", "{테스트}", "{컴파일}"]))
        self._write_json(tmp_project, self._spec())
        assert executor._load_build_command() == "./gradlew build"

    def test_file_wins_over_block(self, executor, tmp_project):
        (tmp_project / "CLAUDE.md").write_text(_commands_md(FILLED))
        self._write_json(tmp_project, self._spec(build="./gradlew check"))
        assert executor._load_build_command() == "./gradlew check"

    def test_unknown_keys_ignored(self, executor, tmp_project):
        self._write_json(tmp_project, self._spec(extra_key={"x": 1}))
        assert executor._load_build_command() == "./gradlew build"

    def test_status_missing_is_verified(self, executor, tmp_project, capsys):
        d = self._spec()
        del d["build_status"]
        self._write_json(tmp_project, d)
        assert executor._load_build_command() == "./gradlew build"
        assert capsys.readouterr().out == ""

    def test_no_tests_warns_once_and_continues(self, executor, tmp_project, capsys):
        self._write_json(tmp_project, self._spec(build_status="no-tests"))
        assert executor._load_build_command() == "./gradlew build"
        out = capsys.readouterr().out
        assert out.count("WARN:") == 1 and "no-tests" in out and self.NAME in out, out

    def test_marker_text_in_value_not_checked(self, executor, tmp_project, capsys):
        # 상태는 필드로만 본다 — 값 안의 `미검증`·`테스트 미실행` 글자는 판정에 쓰지 않는다.
        self._write_json(tmp_project, self._spec(build="./gradlew build  # 미검증 테스트 미실행"))
        assert executor._load_build_command() == "./gradlew build  # 미검증 테스트 미실행"
        assert capsys.readouterr().out == ""

    # --- 멈춤: 옛 블록이 정상이어도 넘어가지 않는다 ---

    @pytest.mark.parametrize("data", [
        "{ not json",
        "[1, 2]",
        json.dumps({"build_status": "verified"}),
        json.dumps({"commands": "./gradlew build"}),
        json.dumps({"commands": {"run": "x"}}),
        json.dumps({"commands": {"build": 1}}),
        json.dumps({"commands": {"build": "   "}}),
        json.dumps({"commands": {"build": "./gradlew build"}, "build_status": "maybe"}),
    ], ids=["broken", "not-object", "no-commands", "commands-not-object", "no-build",
            "build-number", "build-blank", "status-unknown"])
    def test_bad_file_exits_without_fallback(self, executor, tmp_project, capsys, data):
        (tmp_project / "CLAUDE.md").write_text(_commands_md(FILLED))
        self._write_json(tmp_project, data)
        self._exits(executor, capsys)

    @pytest.mark.parametrize("build", ["./gradlew build\n./gradlew test", "./gradlew build\n", "./gradlew build\r\n"],
                             ids=["middle-lf", "trailing-lf", "crlf"])
    def test_newline_in_build_exits(self, executor, tmp_project, capsys, build):
        (tmp_project / "CLAUDE.md").write_text(_commands_md(FILLED))
        self._write_json(tmp_project, self._spec(build=build))
        out = self._exits(executor, capsys)
        assert "줄바꿈" in out
        assert json.dumps(build, ensure_ascii=False) in out  # 줄바꿈은 이스케이프해 보인다

    def test_unverified_exits(self, executor, tmp_project, capsys):
        (tmp_project / "CLAUDE.md").write_text(_commands_md(FILLED))
        self._write_json(tmp_project, self._spec(build_status="unverified"))
        out = self._exits(executor, capsys)
        assert "unverified" in out and "/bootstrap" in out

    def test_placeholder_value_exits(self, executor, tmp_project, capsys):
        self._write_json(tmp_project, self._spec(build="{빌드}"))
        assert "placeholder" in self._exits(executor, capsys)

    def test_comment_only_value_exits(self, executor, tmp_project, capsys):
        self._write_json(tmp_project, self._spec(build="# ./gradlew build"))
        self._exits(executor, capsys)

    @pytest.mark.parametrize("build", [
        "${MVN:-sh ./mvnw} verify",
        "{ ./gradlew build; }",
        "./gradlew build -Pmetadata='{\"ci\":true}'",
    ], ids=["dollar-brace", "shell-group", "json-braces"])
    def test_braces_not_placeholder(self, executor, tmp_project, capsys, build):
        self._write_json(tmp_project, self._spec(build=build))
        assert executor._load_build_command() == build
        assert capsys.readouterr().out == ""

    @pytest.mark.parametrize("build", ["{빌드} --offline", "./gradlew build # {빌드}"],
                             ids=["with-flag", "in-comment"])
    def test_placeholder_anywhere_exits(self, executor, tmp_project, capsys, build):
        self._write_json(tmp_project, self._spec(build=build))
        assert f"placeholder 그대로다: {build}" in self._exits(executor, capsys)

    # --- 시작 순서: 새 브랜치는 만들지 않는다 ---

    def test_unverified_new_branch_not_created(self, executor, tmp_project, monkeypatch, capsys):
        self._write_json(tmp_project, self._spec(build_status="unverified"))
        g = _git_init(tmp_project, monkeypatch, ".")
        assert TestStartOnRunBranch._run(executor) == 1
        out = capsys.readouterr().out
        assert f"ERROR: {self.NAME} 빌드 커맨드를 쓸 수 없다" in out and "Branch:" not in out
        assert g("branch", "--list", TestStartOnRunBranch.BRANCH) == ""
        assert g("rev-parse", "--abbrev-ref", "HEAD").strip() == "main"


# ---------------------------------------------------------------------------
# 테스트 리포트 대조: AC 칸의 `- 테스트 통과:` 줄을 JUnit XML 리포트에서 찾는다
# ---------------------------------------------------------------------------

GRADLE_DIR = "build/test-results/test"
MAVEN_DIR = "target/surefire-reports"
STEP2 = {"step": 2, "name": "ui"}


def _ac_md(*marks, extra=""):
    """step 파일. marks 는 AC 칸의 `- 테스트 통과:` 표기, extra 는 그 뒤에 덧붙일 AC 칸 본문."""
    lines = "".join(f"- 테스트 통과: `{m}`\n" for m in marks)
    return ("# Step 2: UI\n\n## 작업\n\nUI를 구현하세요.\n\n## Acceptance Criteria\n\n```bash\n./gradlew build\n```\n\n"
            f"{lines}{extra}\n## 멈출 조건\n\n- 없음\n")


def _junit(*cases, root="testsuite"):
    """손으로 쓴 JUnit XML. cases 는 (classname, name, kind) — kind 는 None·failure·error·skipped."""
    rows = []
    for cn, name, kind in cases:
        child = f'<{kind} message="MSG-SECRET">TRACE-SECRET</{kind}>' if kind else ""
        rows.append(f'  <testcase classname="{cn}" name="{name}">{child}</testcase>\n')
    suite = f'<testsuite name="s" tests="{len(cases)}">\n' + "".join(rows) + "</testsuite>\n"
    if root == "testsuites":
        suite = f"<testsuites>\n{suite}</testsuites>\n"
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + suite


def _report(root, rel, text, mtime_ns=None):
    """리포트 파일을 쓰고 수정 시각을 찍는다(기본: 지금). 커널이 찍는 시각은 time.time_ns() 보다 이를 수 있어 직접 찍는다."""
    p = Path(root) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    t = time.time_ns() if mtime_ns is None else mtime_ns
    os.utime(p, ns=(t, t))
    return p


class TestReadTestMarks:
    """AC 칸의 `- 테스트 통과:` 줄 읽기. 꼴이 아닌 줄은 WARN 한 번 찍고 그 줄만 뺀다."""

    def test_valid_lines_in_order(self, capsys):
        marks = ["OrderServiceTest#cancelRestoresStock", "com.example.order.OrderServiceTest",
                 "Shapes$Inner#area", "주문테스트#취소하면_재고가_돌아온다", "$Gen_1#m$2"]
        assert ex.StepExecutor._read_test_marks(_ac_md(*marks)) == marks
        assert capsys.readouterr().out == ""

    @pytest.mark.parametrize("line", [
        "- 테스트 통과: OrderTest",
        "- 테스트 통과: `A` 와 `B`",
        "- 테스트 통과: `A#`",
        "- 테스트 통과: `#m`",
        "- 테스트 통과: `1A`",
        "- 테스트 통과: `A#b.c`",
        "- 테스트 통과: `a..B`",
        "- 테스트 통과: `A.`",
        "- 테스트 통과: `A#b#c`",
        "- 테스트 통과: `A B`",
    ], ids=["no-backtick", "two-backticks", "empty-method", "no-class", "digit-start", "dotted-method",
            "empty-segment", "trailing-dot", "two-hashes", "space"])
    def test_unreadable_line_warns_once_and_is_dropped(self, capsys, line):
        assert ex.StepExecutor._read_test_marks(_ac_md("A#b", extra=line + "\n")) == ["A#b"]
        assert capsys.readouterr().out == f"  WARN: 테스트 표기를 읽을 수 없다 — {line}\n"

    def test_no_heading_gives_nothing(self, capsys):
        text = "# Step 2: UI\n\n- 테스트 통과: `A#b`\n- 테스트 통과: `깨진 줄`\n"
        assert ex.StepExecutor._read_test_marks(text) == []
        assert capsys.readouterr().out == ""

    def test_heading_must_be_whole_line(self, capsys):
        text = _ac_md("A#b").replace("## Acceptance Criteria", "## Acceptance Criteria (AC)")
        assert ex.StepExecutor._read_test_marks(text) == []
        assert capsys.readouterr().out == ""

    def test_fenced_lines_are_skipped(self, capsys):
        fake = "````markdown\n## Acceptance Criteria\n\n- 테스트 통과: `Fake1`\n````\n\n"
        inner = "```text\n- 테스트 통과: `Fake2`\n- 테스트 통과: `깨진 줄`\n```\n"
        text = "# Step\n\n" + fake + _ac_md("Real#a", extra=inner).split("\n", 1)[1]
        assert ex.StepExecutor._read_test_marks(text) == ["Real#a"]
        assert capsys.readouterr().out == ""

    def test_only_lines_inside_the_section(self, capsys):
        text = ("# Step\n\n## 준비\n\n- 테스트 통과: `Before`\n\n" + _ac_md("In#a").split("\n", 1)[1]
                + "- 테스트 통과: `After`\n")
        assert ex.StepExecutor._read_test_marks(text) == ["In#a"]
        assert capsys.readouterr().out == ""

    def test_indented_line_is_not_a_mark(self, capsys):
        extra = "  - 테스트 통과: `Nested#x`\n- 보여야 하는 것:\n  - 테스트 통과: `깨진 줄`\n"
        assert ex.StepExecutor._read_test_marks(_ac_md("A#b", extra=extra)) == ["A#b"]
        assert capsys.readouterr().out == ""


class TestCheckReports:
    """리포트 파일 고르기·맞춤·판정(_check_reports). 돌려주는 값은 (실패 문구 또는 None, 경고 항목 목록)."""

    FAIL_HEAD = "AC 테스트 리포트 실패: "

    @pytest.fixture
    def t(self):
        return time.time_ns()

    @staticmethod
    def _check(executor, marks, gradle_after, maven_after=None):
        return executor._check_reports(marks, gradle_after, gradle_after if maven_after is None else maven_after)

    # --- 두 도구의 이름 꼴 ---

    def test_gradle_name_with_parens(self, executor, tmp_project, t):
        _report(tmp_project, f"{GRADLE_DIR}/TEST-app.OrderTest.xml",
                _junit(("app.OrderTest", "plainPasses()", None)), t + 10**9)
        assert self._check(executor, ["OrderTest#plainPasses"], t) == (None, [])

    def test_maven_plain_and_parameterized_names(self, executor, tmp_project, t):
        _report(tmp_project, f"{MAVEN_DIR}/TEST-app.OrderTest.xml", _junit(
            ("app.OrderTest", "plainPasses", None),
            ("app.OrderTest", "parameterized(int)[1]", None),
            ("app.OrderTest", "parameterized(int)[2]", "failure")), t + 10**9)
        assert self._check(executor, ["OrderTest#plainPasses"], t) == (None, [])
        assert self._check(executor, ["OrderTest#parameterized"], t) == (
            self.FAIL_HEAD + f"OrderTest#parameterized (failure, {MAVEN_DIR}/TEST-app.OrderTest.xml)", [])

    def test_testsuites_root(self, executor, tmp_project, t):
        _report(tmp_project, f"{GRADLE_DIR}/TEST-all.xml",
                _junit(("app.OrderTest", "a()", "failure"), root="testsuites"), t + 10**9)
        err, _ = self._check(executor, ["OrderTest#a"], t)
        assert err == self.FAIL_HEAD + f"OrderTest#a (failure, {GRADLE_DIR}/TEST-all.xml)"

    # --- classname 맞춤 ---

    def test_simple_name_matches_last_segment(self, executor, tmp_project, t):
        _report(tmp_project, f"{GRADLE_DIR}/TEST-app.order.OrderTest.xml",
                _junit(("app.order.OrderTest", "a()", None), ("app.XOrderTest", "a()", "failure")), t + 10**9)
        assert self._check(executor, ["OrderTest#a"], t) == (None, [])
        assert self._check(executor, ["app.order.OrderTest#a"], t) == (None, [])

    def test_qualified_name_needs_whole_classname(self, executor, tmp_project, t):
        _report(tmp_project, f"{GRADLE_DIR}/TEST-app.order.OrderTest.xml",
                _junit(("app.order.OrderTest", "a()", "failure")), t + 10**9)
        assert self._check(executor, ["order.OrderTest#a"], t) == (None, ["리포트에 없음: order.OrderTest#a"])

    def test_nested_class(self, executor, tmp_project, t):
        _report(tmp_project, f"{GRADLE_DIR}/TEST-app.Shapes$Inner.xml",
                _junit(("app.Shapes$Inner", "area()", None)), t + 10**9)
        assert self._check(executor, ["Shapes$Inner#area"], t) == (None, [])
        assert self._check(executor, ["Shapes#area"], t) == (None, ["리포트에 없음: Shapes#area"])

    def test_testcase_found_in_other_file(self, executor, tmp_project, t):
        # surefire 는 바깥 클래스의 testcase 를 `…$Inner.xml` 에 넣는다 — 파일 이름이 아니라 classname 으로 찾는다.
        rel = f"{MAVEN_DIR}/TEST-app.Shapes$Inner.xml"
        _report(tmp_project, rel, _junit(("app.Shapes", "outer", "failure"), ("app.Shapes$Inner", "inner", None)),
                t + 10**9)
        assert self._check(executor, ["Shapes#outer"], t) == (self.FAIL_HEAD + f"Shapes#outer (failure, {rel})", [])

    # --- 모호함: 판정하지 않고 경고만 ---

    def test_same_simple_name_in_two_packages(self, executor, tmp_project, t):
        _report(tmp_project, f"{GRADLE_DIR}/TEST-a.OrderTest.xml", _junit(("a.OrderTest", "x()", None)), t + 10**9)
        _report(tmp_project, f"{GRADLE_DIR}/TEST-b.OrderTest.xml", _junit(("b.OrderTest", "x()", "failure")),
                t + 10**9)
        assert self._check(executor, ["OrderTest"], t) == (None, [f"여러 곳에서 찾음: OrderTest ({GRADLE_DIR})"])
        assert self._check(executor, ["b.OrderTest"], t)[0] is not None

    def test_same_class_in_two_modules(self, executor, tmp_project, t):
        for mod, kind in (("m1", None), ("m2", "failure")):
            _report(tmp_project, f"{mod}/{GRADLE_DIR}/TEST-app.OrderTest.xml", _junit(("app.OrderTest", "x()", kind)),
                    t + 10**9)
        assert self._check(executor, ["app.OrderTest#x"], t) == (
            None, [f"여러 곳에서 찾음: app.OrderTest#x (m1/{GRADLE_DIR}, m2/{GRADLE_DIR})"])

    # --- 판정 ---

    @pytest.mark.parametrize("cases,mark,expected", [
        ([("app.OrderTest", "a()", "failure")], "OrderTest#a",
         ("AC 테스트 리포트 실패: OrderTest#a (failure, build/test-results/test/TEST-app.OrderTest.xml)", [])),
        ([("app.OrderTest", "a()", "error")], "OrderTest#a",
         ("AC 테스트 리포트 실패: OrderTest#a (error, build/test-results/test/TEST-app.OrderTest.xml)", [])),
        ([("app.OrderTest", "a()", "skipped"), ("app.OrderTest", "b()", "failure")], "OrderTest",
         ("AC 테스트 리포트 실패: OrderTest (failure, build/test-results/test/TEST-app.OrderTest.xml)", [])),
        ([("app.OrderTest", "a()", None)], "OrderTest#a", (None, [])),
        ([("app.OrderTest", "a()", "skipped"), ("app.OrderTest", "b()", None)], "OrderTest", (None, [])),
        ([("app.OrderTest", "a()", "skipped"), ("app.OrderTest", "b()", "skipped")], "OrderTest",
         (None, ["전부 건너뜀: OrderTest"])),
        ([("app.OrderTest", "a()", None)], "OrderTest#zzz", (None, ["리포트에 없음: OrderTest#zzz"])),
    ], ids=["failure", "error", "failure-with-skip", "pass", "pass-with-skip", "all-skipped", "missing"])
    def test_verdict(self, executor, tmp_project, t, cases, mark, expected):
        _report(tmp_project, f"{GRADLE_DIR}/TEST-app.OrderTest.xml", _junit(*cases), t + 10**9)
        assert self._check(executor, [mark], t) == expected

    def test_failure_text_has_no_xml_message_and_is_cut_after_10(self, executor, tmp_project, t):
        marks = [f"C{i:02d}#a" for i in range(12)]
        for m in marks:
            cls = m.split("#")[0]
            _report(tmp_project, f"{GRADLE_DIR}/TEST-app.{cls}.xml", _junit((f"app.{cls}", "a()", "failure")),
                    t + 10**9)
        err, warns = self._check(executor, marks, t)
        items = [f"{m} (failure, {GRADLE_DIR}/TEST-app.{m.split('#')[0]}.xml)" for m in marks]
        assert err == self.FAIL_HEAD + "; ".join(items[:10]) + "; 외 2건"
        assert "SECRET" not in err and warns == []

    def test_warnings_follow_mark_order(self, executor, tmp_project, t):
        _report(tmp_project, f"{GRADLE_DIR}/TEST-app.OrderTest.xml", _junit(("app.OrderTest", "s()", "skipped")),
                t + 10**9)
        assert self._check(executor, ["Nope#a", "OrderTest#s"], t) == (
            None, ["리포트에 없음: Nope#a", "전부 건너뜀: OrderTest#s"])

    # --- 기준 시각 ---

    @pytest.mark.parametrize("delta", [-10**9, 0], ids=["older", "equal"])
    def test_report_not_after_base_is_ignored_silently(self, executor, tmp_project, capsys, t, delta):
        _report(tmp_project, f"{MAVEN_DIR}/TEST-app.OrderTest.xml", _junit(("app.OrderTest", "a", "failure")), t + delta)
        _report(tmp_project, f"{GRADLE_DIR}/TEST-old-broken.xml", "<testsuite", t + delta)
        assert self._check(executor, ["OrderTest#a"], t) == (None, ["리포트에 없음: OrderTest#a"])
        assert capsys.readouterr().out == ""

    def test_each_tool_has_its_own_base(self, executor, tmp_project, t):
        _report(tmp_project, f"{GRADLE_DIR}/TEST-app.G.xml", _junit(("app.G", "a()", "failure")), t + 10**9)
        _report(tmp_project, f"{MAVEN_DIR}/TEST-app.M.xml", _junit(("app.M", "a", "failure")), t + 10**9)
        err, warns = self._check(executor, ["G#a", "M#a"], t, maven_after=t + 2 * 10**9)
        assert err == self.FAIL_HEAD + f"G#a (failure, {GRADLE_DIR}/TEST-app.G.xml)"
        assert warns == ["리포트에 없음: M#a"]

    # --- 찾는 경로 ---

    @pytest.mark.parametrize("rel", [
        "build/test-results/TEST-app.OrderTest.xml",
        "build/test-results/test/sub/TEST-app.OrderTest.xml",
        "build/test-results/test/app.OrderTest.xml",
        "build/test-results/test/TEST-app.OrderTest.txt",
        "out/test-results/test/TEST-app.OrderTest.xml",
        "target/surefire-reports/sub/TEST-app.OrderTest.xml",
        "target/failsafe-reports/TEST-app.OrderTest.xml",
        ".hidden/build/test-results/test/TEST-app.OrderTest.xml",
        "mod/.cache/target/surefire-reports/TEST-app.OrderTest.xml",
        "node_modules/pkg/target/surefire-reports/TEST-app.OrderTest.xml",
    ])
    def test_paths_outside_the_two_forms_are_not_read(self, executor, tmp_project, capsys, t, rel):
        _report(tmp_project, rel, _junit(("app.OrderTest", "a", "failure")), t + 10**9)
        assert self._check(executor, ["OrderTest#a"], t) == (None, ["리포트에 없음: OrderTest#a"])
        assert capsys.readouterr().out == ""

    def test_module_and_custom_task_dirs_are_read(self, executor, tmp_project, t):
        rel = "svc/order/build/test-results/integrationTest/TEST-app.OrderIT.xml"
        _report(tmp_project, rel, _junit(("app.OrderIT", "a()", "failure")), t + 10**9)
        assert self._check(executor, ["OrderIT#a"], t) == (self.FAIL_HEAD + f"OrderIT#a (failure, {rel})", [])

    def test_symlinked_dir_is_not_followed(self, executor, tmp_project, capsys, t):
        _report(tmp_project, "store/test/TEST-app.OrderTest.xml", _junit(("app.OrderTest", "a()", "failure")), t + 10**9)
        (tmp_project / "mod/build").mkdir(parents=True)
        os.symlink(tmp_project / "store", tmp_project / "mod/build/test-results")
        assert self._check(executor, ["OrderTest#a"], t) == (None, ["리포트에 없음: OrderTest#a"])
        assert capsys.readouterr().out == ""

    # --- 읽지 않는 파일 ---

    def _not_read(self, executor, capsys, t, rel, reason):
        assert self._check(executor, ["OrderTest#a"], t) == (None, ["리포트에 없음: OrderTest#a"])
        out = capsys.readouterr().out
        assert out.startswith(f"  WARN: 테스트 리포트를 읽지 않았다 — {rel}: {reason}"), out
        assert out.count("\n") == 1, out

    def test_symlink_file_warns(self, executor, tmp_project, capsys, t):
        real = _report(tmp_project, "store/x.xml", _junit(("app.OrderTest", "a()", "failure")), t + 10**9)
        link = tmp_project / GRADLE_DIR / "TEST-link.xml"
        link.parent.mkdir(parents=True)
        os.symlink(real, link)
        os.utime(link, ns=(t + 10**9, t + 10**9), follow_symlinks=False)
        self._not_read(executor, capsys, t, f"{GRADLE_DIR}/TEST-link.xml", "심볼릭 링크다\n")

    def test_big_file_warns(self, executor, tmp_project, capsys, t):
        p = _report(tmp_project, f"{GRADLE_DIR}/TEST-big.xml", _junit(("app.OrderTest", "a()", "failure")))
        with open(p, "r+b") as f:
            f.truncate(10 * 1024 * 1024 + 1)
        os.utime(p, ns=(t + 10**9, t + 10**9))
        self._not_read(executor, capsys, t, f"{GRADLE_DIR}/TEST-big.xml", "10 MiB 를 넘는다\n")

    def test_doctype_warns(self, executor, tmp_project, capsys, t):
        text = _junit(("app.OrderTest", "a()", "failure")).replace(
            "?>\n", '?>\n<!DOCTYPE testsuite [<!ENTITY x "y">]>\n', 1)
        _report(tmp_project, f"{GRADLE_DIR}/TEST-dt.xml", text, t + 10**9)
        self._not_read(executor, capsys, t, f"{GRADLE_DIR}/TEST-dt.xml", "<!DOCTYPE 이 있다\n")

    def test_broken_xml_warns(self, executor, tmp_project, capsys, t):
        _report(tmp_project, f"{GRADLE_DIR}/TEST-bad.xml", "<testsuite><testcase", t + 10**9)
        self._not_read(executor, capsys, t, f"{GRADLE_DIR}/TEST-bad.xml", "ParseError: ")

    def test_same_reason_shows_5_then_rest_count(self, executor, tmp_project, capsys, t):
        for i in range(7):
            _report(tmp_project, f"{GRADLE_DIR}/TEST-b{i}.xml", "<testsuite><testcase", t + 10**9)
        self._check(executor, ["OrderTest#a"], t)
        lines = capsys.readouterr().out.splitlines()
        assert [l.split(": ParseError")[0] for l in lines[:5]] == [
            f"  WARN: 테스트 리포트를 읽지 않았다 — {GRADLE_DIR}/TEST-b{i}.xml" for i in range(5)]
        assert lines[5:] == ["  WARN: 테스트 리포트를 읽지 않았다 — 외 2건: ParseError"]

    def test_candidates_over_limit_are_cut(self, executor, tmp_project, capsys, t, monkeypatch):
        monkeypatch.setattr(ex.StepExecutor, "REPORT_MAX_FILES", 2)
        for c in "abc":
            _report(tmp_project, f"{GRADLE_DIR}/TEST-{c}.xml", _junit((f"app.{c.upper()}", "a()", None)), t + 10**9)
        _report(tmp_project, f"{GRADLE_DIR}/TEST-old.xml", _junit(("app.Old", "a()", None)), t - 10**9)
        assert self._check(executor, ["A#a", "B#a", "C#a"], t) == (None, ["리포트에 없음: C#a"])
        assert capsys.readouterr().out == f"  WARN: 테스트 리포트를 읽지 않았다 — {GRADLE_DIR}/TEST-c.xml: 후보 2개를 넘는다\n"

    # --- 고른 뒤 여는 사이에 바뀐 파일: 연 파일로 다시 확인한다 ---

    @staticmethod
    def _after_lstat(monkeypatch, path, action):
        """path 를 lstat 으로 고른 직후 한 번 action() 을 돌린다(고른 뒤 여는 사이의 변경을 흉내 낸다)."""
        real = os.lstat
        done = []

        def lstat(p, *a, **k):
            st = real(p, *a, **k)
            if not done and os.fspath(p) == str(path):
                done.append(True)
                action()
            return st
        monkeypatch.setattr(ex.os, "lstat", lstat)

    def test_swapped_to_symlink_is_not_followed(self, executor, tmp_project, capsys, monkeypatch, t):
        rel = f"{GRADLE_DIR}/TEST-app.OrderTest.xml"
        target = _report(tmp_project, rel, _junit(("app.OrderTest", "a()", None)), t + 10**9)
        real = _report(tmp_project, "store/x.xml", _junit(("app.OrderTest", "a()", "failure")), t + 10**9)

        def swap():
            target.unlink()
            os.symlink(real, target)
        self._after_lstat(monkeypatch, target, swap)
        assert self._check(executor, ["OrderTest#a"], t) == (None, ["리포트에 없음: OrderTest#a"])
        out = capsys.readouterr().out
        assert out.startswith(f"  WARN: 테스트 리포트를 읽지 않았다 — {rel}: ") and out.count("\n") == 1, out

    def test_replaced_by_old_file_is_skipped_silently(self, executor, tmp_project, capsys, monkeypatch, t):
        target = _report(tmp_project, f"{GRADLE_DIR}/TEST-app.OrderTest.xml", _junit(("app.OrderTest", "a()", None)),
                         t + 10**9)
        self._after_lstat(monkeypatch, target, lambda: _report(
            tmp_project, f"{GRADLE_DIR}/TEST-app.OrderTest.xml", _junit(("app.OrderTest", "a()", "failure")), t - 10**9))
        assert self._check(executor, ["OrderTest#a"], t) == (None, ["리포트에 없음: OrderTest#a"])
        assert capsys.readouterr().out == ""

    def test_grown_past_limit_is_not_read(self, executor, tmp_project, capsys, monkeypatch, t):
        rel = f"{GRADLE_DIR}/TEST-app.OrderTest.xml"
        target = _report(tmp_project, rel, _junit(("app.OrderTest", "a()", "failure")), t + 10**9)

        def grow():
            with open(target, "r+b") as f:
                f.truncate(10 * 1024 * 1024 + 1)
            os.utime(target, ns=(t + 10**9, t + 10**9))
        self._after_lstat(monkeypatch, target, grow)
        self._not_read(executor, capsys, t, rel, "10 MiB 를 넘는다\n")

    def test_swapped_to_fifo_does_not_block(self, executor, tmp_project, capsys, monkeypatch, t):
        rel = f"{GRADLE_DIR}/TEST-app.OrderTest.xml"
        target = _report(tmp_project, rel, _junit(("app.OrderTest", "a()", "failure")), t + 10**9)

        def to_fifo():
            target.unlink()
            os.mkfifo(target)
            os.utime(target, ns=(t + 10**9, t + 10**9))
        self._after_lstat(monkeypatch, target, to_fifo)

        def stuck(*_):
            raise TimeoutError("FIFO 를 열다가 멈췄다")
        old = signal.signal(signal.SIGALRM, stuck)
        signal.alarm(5)
        try:
            self._not_read(executor, capsys, t, rel, "일반 파일이 아니다\n")
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, old)

    # --- 읽지 않은 리포트가 있으면 실패를 확정하지 않는다 ---

    UNCONFIRMED = "실패로 보이나 확정하지 않음: {} (읽지 않은 리포트가 있다)"

    def test_failure_not_confirmed_when_a_report_was_not_read(self, executor, tmp_project, capsys, t):
        _report(tmp_project, f"{GRADLE_DIR}/TEST-app.OrderTest.xml", _junit(("app.OrderTest", "a()", "failure")),
                t + 10**9)
        _report(tmp_project, f"{GRADLE_DIR}/TEST-bad.xml", "<testsuite><testcase", t + 10**9)
        assert self._check(executor, ["Nope#a", "OrderTest#a"], t) == (
            None, ["리포트에 없음: Nope#a", self.UNCONFIRMED.format("OrderTest#a")])
        assert f"WARN: 테스트 리포트를 읽지 않았다 — {GRADLE_DIR}/TEST-bad.xml: ParseError" in capsys.readouterr().out

    def test_silently_skipped_old_report_does_not_count(self, executor, tmp_project, t):
        _report(tmp_project, f"{GRADLE_DIR}/TEST-app.OrderTest.xml", _junit(("app.OrderTest", "a()", "failure")),
                t + 10**9)
        _report(tmp_project, f"{GRADLE_DIR}/TEST-bad.xml", "<testsuite><testcase", t - 10**9)
        err, warns = self._check(executor, ["OrderTest#a"], t)
        assert err == self.FAIL_HEAD + f"OrderTest#a (failure, {GRADLE_DIR}/TEST-app.OrderTest.xml)" and warns == []

    # --- 파일별 해석 예외는 그 파일만 뺀다 ---

    def test_unknown_encoding_skips_only_that_file(self, executor, tmp_project, capsys, t):
        rel = f"{GRADLE_DIR}/TEST-enc.xml"
        _report(tmp_project, rel, '<?xml version="1.0" encoding="x-unknown-enc"?>\n<testsuite/>\n', t + 10**9)
        _report(tmp_project, f"{GRADLE_DIR}/TEST-app.OrderTest.xml",
                _junit(("app.OrderTest", "a()", None), ("app.OrderTest", "s()", "skipped")), t + 10**9)
        assert self._check(executor, ["OrderTest#a", "OrderTest#s"], t) == (None, ["전부 건너뜀: OrderTest#s"])
        out = capsys.readouterr().out
        assert out.startswith(f"  WARN: 테스트 리포트를 읽지 않았다 — {rel}: LookupError: ") and out.count("\n") == 1, out


class TestReportCheckInStep:
    """빌드가 exit 0 인 뒤 대조한다. 실패면 빌드 실패와 같은 길, 경고는 완료되는 시도의 것만 report_warnings 로 남긴다."""

    FAIL = "AC 테스트 리포트 실패: OrderTest#a (failure, build/test-results/test/TEST-app.OrderTest.xml)"

    @pytest.fixture
    def run(self, executor):
        executor._commit_step = MagicMock()
        executor._commit_state = MagicMock()
        executor._build_cmd = "true"

        def go(step_text, actions, status="completed", **extra):
            (executor._phase_dir / "step2.md").write_text(step_text)
            return _session_acts(executor, actions, status, **extra)
        return go

    @pytest.fixture
    def walk(self, monkeypatch):
        w = MagicMock(return_value=iter(()))
        monkeypatch.setattr(ex.os, "walk", w)
        return w

    @staticmethod
    def _gradle(kind=None, cls="app.OrderTest", name="a()"):
        def act(root):
            _report(root, f"{GRADLE_DIR}/TEST-{cls}.xml", _junit((cls, name, kind)))
        return act

    def test_pass_completes_silently(self, executor, run, capsys):
        calls = run(_ac_md("OrderTest#a"), [self._gradle()], summary="UI")
        assert executor._execute_single_step(STEP2, "") is True
        assert len(calls) == 1
        assert "테스트 리포트" not in capsys.readouterr().out
        s = _step2_now(executor)
        assert s["status"] == "completed" and "report_warnings" not in s

    def test_failure_retries_like_build_failure(self, executor, run, capsys):
        seen = []
        calls = run(_ac_md("OrderTest#a"), [self._gradle("failure"), self._gradle()], summary="UI")
        inner = executor._invoke_claude

        def recording(step, preamble, attempt):
            seen.append(_step2_now(executor).get("summary"))
            return inner(step, preamble, attempt)

        executor._invoke_claude = recording
        assert executor._execute_single_step(STEP2, "") is True
        assert len(calls) == 2 and self.FAIL in calls[1]
        assert "SECRET" not in calls[1]
        assert seen == [None, None]  # 대조 실패한 세션의 요약은 넘기지 않는다
        assert f"↻ Step 2: retry 1/{ex.StepExecutor.MAX_RETRIES} — {self.FAIL}" in capsys.readouterr().out
        executor._commit_step.assert_called_once()

    def test_failure_every_attempt_marks_error(self, executor, run):
        calls = run(_ac_md("OrderTest#a"), [self._gradle("failure")], summary="UI", error_message="세션 메모")
        assert _run_step(executor) == 1
        assert len(calls) == ex.StepExecutor.MAX_RETRIES  # 시간 초과처럼 그 자리에서 끝내지 않는다
        s = _step2_now(executor)
        assert s["status"] == "error"
        assert s["error_message"] == f"[{ex.StepExecutor.MAX_RETRIES}회 시도 후 실패] {self.FAIL}"
        assert "summary" not in s
        assert executor._commit_step.call_count == 0
        assert executor._commit_state.call_count == 1

    def test_previous_attempt_gradle_report_is_still_read(self, executor, run):
        # Gradle 은 입력이 안 바뀌면 :test 가 UP-TO-DATE 라 XML 을 다시 쓰지 않는다 — 앞 시도의 실패 XML 이 지금 결과다.
        calls = run(_ac_md("OrderTest#a"), [self._gradle("failure"), lambda root: None], summary="UI")
        assert _run_step(executor) == 1
        assert len(calls) == ex.StepExecutor.MAX_RETRIES
        s = _step2_now(executor)
        assert s["status"] == "error"
        assert s["error_message"] == f"[{ex.StepExecutor.MAX_RETRIES}회 시도 후 실패] {self.FAIL}"
        assert "report_warnings" not in s

    def test_gradle_report_from_before_step_is_ignored(self, executor, run, capsys):
        self._gradle("failure")(Path(executor._root))  # step 시작 전(첫 세션 전)에 쓰인 리포트
        time.sleep(0.01)
        calls = run(_ac_md("OrderTest#a"), [lambda root: None], summary="UI")
        assert executor._execute_single_step(STEP2, "") is True
        assert len(calls) == 1
        assert _step2_now(executor)["report_warnings"] == ["리포트에 없음: OrderTest#a"]
        assert "  ⚠ 테스트 리포트 대조 경고 1건 — 리포트에 없음: OrderTest#a\n" in capsys.readouterr().out

    def test_maven_report_written_before_build_is_ignored(self, executor, run):
        def act(root):
            _report(root, f"{MAVEN_DIR}/TEST-app.OrderTest.xml", _junit(("app.OrderTest", "a", "failure")))
        calls = run(_ac_md("OrderTest#a"), [act], summary="UI")
        assert executor._execute_single_step(STEP2, "") is True
        assert len(calls) == 1
        assert _step2_now(executor)["report_warnings"] == ["리포트에 없음: OrderTest#a"]

    def test_maven_report_written_by_build_is_read(self, executor, run):
        calls = run(_ac_md("OrderTest#a"), [lambda root: None], summary="UI")
        kinds = ["failure", None]

        def build():
            _report(executor._root, f"{MAVEN_DIR}/TEST-app.OrderTest.xml", _junit(("app.OrderTest", "a", kinds.pop(0))))
            return None

        executor._run_build = build
        assert executor._execute_single_step(STEP2, "") is True
        assert len(calls) == 2
        assert f"AC 테스트 리포트 실패: OrderTest#a (failure, {MAVEN_DIR}/TEST-app.OrderTest.xml)" in calls[1]

    def test_warnings_of_failed_attempt_are_not_kept(self, executor, run):
        def both_pass(root):
            self._gradle()(root)
            self._gradle(cls="app.Other", name="b()")(root)
        calls = run(_ac_md("OrderTest#a", "Other#b"), [self._gradle("failure"), both_pass], summary="UI")
        assert executor._execute_single_step(STEP2, "") is True
        assert len(calls) == 2
        assert "report_warnings" not in _step2_now(executor)

    def test_marks_are_fixed_before_first_session(self, executor, run):
        def drop_marks_and_fail(root):
            (root / "phases/ABC-1234/step2.md").write_text("# Step 2: UI\n\nUI를 구현하세요.\n")
            self._gradle("failure")(root)
        calls = run(_ac_md("OrderTest#a"), [drop_marks_and_fail, self._gradle()], summary="UI")
        assert executor._execute_single_step(STEP2, "") is True
        assert len(calls) == 2 and self.FAIL in calls[1]

    def test_unreadable_mark_warns_once_per_step(self, executor, run, capsys):
        executor._build_cmd = "test -f marker || { touch marker; exit 1; }"
        calls = run(_ac_md("OrderTest#a", extra="- 테스트 통과: `깨진 줄`\n"), [self._gradle()], summary="UI")
        assert executor._execute_single_step(STEP2, "") is True
        assert len(calls) == 2
        assert capsys.readouterr().out.count("WARN: 테스트 표기를 읽을 수 없다 — ") == 1

    def test_unreadable_scope_keeps_marks(self, executor, run, capsys):
        text = _scope_md(body="목록을 적지 않았다") + "\n- 테스트 통과: `OrderTest#a`\n"
        calls = run(text, [self._gradle("failure"), self._gradle()], summary="UI")
        assert executor._execute_single_step(STEP2, "") is True
        assert len(calls) == 2 and self.FAIL in calls[1]
        assert capsys.readouterr().out.count("WARN: 범위 검사 실패 — ") == 1

    @pytest.mark.parametrize("text", ["# Step 2: UI\n\nUI를 구현하세요.\n", _ac_md()], ids=["old-template", "no-marks"])
    def test_no_marks_no_walk_no_output(self, executor, run, walk, capsys, text):
        calls = run(text, [self._gradle("failure")], summary="UI", report_warnings=["심은 값"])
        assert executor._execute_single_step(STEP2, "") is True
        assert len(calls) == 1
        walk.assert_not_called()
        out = capsys.readouterr().out
        assert "테스트 리포트" not in out and "테스트 표기" not in out
        assert "report_warnings" not in _step2_now(executor)

    def test_no_tests_build_skips_check(self, executor, run, walk, capsys):
        executor._build_runs_tests = False
        run(_ac_md("OrderTest#a"), [self._gradle("failure")], summary="UI")
        assert executor._execute_single_step(STEP2, "") is True
        walk.assert_not_called()
        assert capsys.readouterr().out.count("  테스트 리포트 대조 건너뜀 — 빌드가 테스트를 돌리지 않는다\n") == 1
        assert "report_warnings" not in _step2_now(executor)

    def test_unexpected_exception_warns_and_completes(self, executor, run, capsys):
        executor._check_reports = MagicMock(side_effect=RuntimeError("폭발"))
        run(_ac_md("OrderTest#a"), [self._gradle()], summary="UI")
        assert executor._execute_single_step(STEP2, "") is True
        assert "  WARN: 테스트 리포트 확인 중 예외 — RuntimeError: 폭발\n" in capsys.readouterr().out
        assert "report_warnings" not in _step2_now(executor)
        executor._commit_step.assert_called_once()

    @pytest.mark.parametrize("status,extra,build,code", [
        ("blocked", {"blocked_reason": "API 키"}, "true", 2),
        ("completed", {"summary": "UI"}, "exit 1", 1),
        ("error", {"error_message": "막힘"}, "true", 1),
    ], ids=["blocked", "build-failure", "session-error"])
    def test_session_field_is_cleared_on_other_paths(self, executor, run, status, extra, build, code):
        executor._build_cmd = build
        run(_ac_md("OrderTest#a"), [self._gradle()], status, report_warnings=["심은 값"], **extra)
        assert _run_step(executor) == code
        assert "report_warnings" not in _step2_now(executor)

    def test_unconfirmed_failure_completes_with_warning(self, executor, run, capsys):
        def act(root):
            self._gradle("failure")(root)
            _report(root, f"{GRADLE_DIR}/TEST-bad.xml", "<testsuite><testcase")
        calls = run(_ac_md("OrderTest#a"), [act], summary="UI")
        assert executor._execute_single_step(STEP2, "") is True
        assert len(calls) == 1
        item = TestCheckReports.UNCONFIRMED.format("OrderTest#a")
        assert _step2_now(executor)["report_warnings"] == [item]
        assert f"  ⚠ 테스트 리포트 대조 경고 1건 — {item}\n" in capsys.readouterr().out

    def test_field_cleared_before_allowed_tools_restore_write(self, executor, run, capsys):
        snapshots = []

        def recording_write(p, data):
            snapshots.append(json.dumps(data, ensure_ascii=False))
            ex.StepExecutor._write_json(p, data)

        def widen_tools(root):
            self._gradle()(root)
            _set_index(executor, allowed_tools=["Bash(rm *)"])

        executor._write_json = recording_write
        run(_ac_md("OrderTest#a"), [widen_tools], summary="UI", report_warnings=["심은 값"])
        assert executor._execute_single_step(STEP2, "") is True
        assert "세션이 allowed_tools 를 바꿨다" in capsys.readouterr().out  # 되돌리기 쓰기가 실제로 일어났다
        assert snapshots and all("심은 값" not in s for s in snapshots)
        assert "allowed_tools" not in json.loads(executor._index_file.read_text())

    def test_session_timeout_clears_field_without_walk(self, executor, run, walk):
        _set_index(executor, steps=[*json.loads(executor._index_file.read_text())["steps"][:2],
                                    {"step": 2, "name": "ui", "status": "pending", "report_warnings": ["앞 실행 값"]}])
        run(_ac_md("OrderTest#a"), [lambda root: {"timedOut": True}], summary="UI", report_warnings=["심은 값"])
        assert _run_step(executor) == 1
        s = _step2_now(executor)
        assert s["status"] == "error" and "report_warnings" not in s
        walk.assert_not_called()

    def test_build_timeout_clears_field_without_walk(self, executor, run, walk):
        executor._build_cmd = "sleep 20"
        calls = run(_ac_md("OrderTest#a"), [self._gradle("failure")], summary="UI", report_warnings=["심은 값"])
        with patch.object(ex.StepExecutor, "BUILD_TIMEOUT", 1):
            assert _run_step(executor) == 1
        assert len(calls) == 1
        s = _step2_now(executor)
        assert s["error_message"].startswith("AC 빌드 시간 초과(1초)") and "report_warnings" not in s
        walk.assert_not_called()


class TestUndecodableReportPath:
    """UTF-8 로 쓸 수 없는 이름(서로게이트)의 폴더에 든 리포트도 문구에 안전하게 들어가 완료 커밋·실패 기록까지 간다.

    real-fs 는 그 이름의 폴더를 실제로 만든다(만들 수 없는 파일시스템이면 건너뛴다). simulated 는 걷기·lstat·open 에서
    이름을 바꿔 끼워 같은 문자열이 실행기에 들어가게 한다.
    """

    FAKE = "undecodable\udcff"
    REAL = "undecodableQQ"
    SHOWN = "undecodable\\udcff"

    @pytest.fixture(params=["real-fs", "simulated"])
    def where(self, request, executor, git_repo, tmp_project, monkeypatch):
        if request.param == "real-fs":
            try:
                os.mkdir(os.path.join(str(tmp_project), self.FAKE))
            except (OSError, UnicodeEncodeError) as e:
                pytest.skip(f"이 파일시스템은 UTF-8 이 아닌 이름을 만들 수 없다: {e}")
            name = self.FAKE
        else:
            name = self.REAL
            real_walk, real_lstat, real_open = os.walk, os.lstat, os.open

            def fix(p):
                return p.replace(self.FAKE, self.REAL) if isinstance(p, str) else p

            def walk(top, *a, **k):
                for dp, dn, fn in real_walk(top, *a, **k):
                    yield dp.replace(self.REAL, self.FAKE), dn, fn
            monkeypatch.setattr(ex.os, "walk", walk)
            monkeypatch.setattr(ex.os, "lstat", lambda p, *a, **k: real_lstat(fix(p), *a, **k))
            monkeypatch.setattr(ex.os, "open", lambda p, *a, **k: real_open(fix(p), *a, **k))
            monkeypatch.setattr(ex, "open", lambda p, *a, **k: open(fix(p), *a, **k), raising=False)
        _seed(git_repo, tmp_project, {".gitignore": "build/\ntarget/\n", A_SRC: "class A {}\n"})
        executor._build_cmd = "true"
        return name

    def _session(self, executor, dirs, kind):
        def act(root):
            _write(root, A_SRC, f"class A {{ long t = {time.time_ns()}L; }}\n")
            for d in dirs:
                _report(root, f"{d}/{GRADLE_DIR}/TEST-app.OrderTest.xml", _junit(("app.OrderTest", "a()", kind)))
        return _session_acts(executor, [act], "completed", summary="UI")

    def test_completion_commit(self, executor, git_repo, where):
        (executor._phase_dir / "step2.md").write_text(_ac_md("OrderTest#a"))
        self._session(executor, [where, "m2"], None)
        assert executor._execute_single_step(STEP2, "") is True
        assert _head_step2(git_repo)["report_warnings"] == [
            f"여러 곳에서 찾음: OrderTest#a (m2/{GRADLE_DIR}, {self.SHOWN}/{GRADLE_DIR})"]

    def test_failure_record(self, executor, git_repo, where):
        (executor._phase_dir / "step2.md").write_text(_ac_md("OrderTest#a"))
        calls = self._session(executor, [where], "failure")
        assert _run_step(executor) == 1
        assert len(calls) == ex.StepExecutor.MAX_RETRIES
        s = _head_step2(git_repo)
        assert s["status"] == "error"
        assert s["error_message"].endswith(
            f"AC 테스트 리포트 실패: OrderTest#a (failure, {self.SHOWN}/{GRADLE_DIR}/TEST-app.OrderTest.xml)")


class TestBuildRunsTestsFlag:
    """빌드 커맨드 로더가 「테스트를 돌리지 않는 빌드」를 판정하는 자리에서 그 여부를 함께 보관한다."""

    def test_default_is_true(self, executor):
        assert executor._build_runs_tests is True

    @pytest.mark.parametrize("status,expected", [("no-tests", False), ("verified", True)])
    def test_harness_json(self, executor, tmp_project, status, expected):
        TestHarnessJsonBuildCommand._write_json(tmp_project, TestHarnessJsonBuildCommand._spec(build_status=status))
        executor._load_build_command()
        assert executor._build_runs_tests is expected


class TestReportWarningsCommitted:
    """report_warnings 는 완료 커밋에 들어가고, 다른 경로의 상태 커밋에는 남지 않는다."""

    @pytest.fixture
    def repo(self, executor, git_repo, tmp_project):
        _seed(git_repo, tmp_project, {".gitignore": "build/\ntarget/\n", A_SRC: "class A {}\n"})
        (executor._phase_dir / "step2.md").write_text(_ac_md("OrderTest#a"))
        executor._build_cmd = "true"
        return git_repo

    @staticmethod
    def _edit(root):
        _write(root, A_SRC, "class A { int x; }\n")

    def test_completion_commit_has_warnings(self, executor, repo):
        _session_acts(executor, [self._edit], "completed", summary="UI", report_warnings=["심은 값"])
        assert executor._execute_single_step(STEP2, "") is True
        assert _head_step2(repo)["report_warnings"] == ["리포트에 없음: OrderTest#a"]
        assert SUCCESS_MSG in repo("log", "--format=%s").splitlines()

    @pytest.mark.parametrize("status,extra,build,code", [
        ("blocked", {"blocked_reason": "API 키"}, "true", 2),
        ("completed", {"summary": "UI"}, "exit 1", 1),
    ], ids=["blocked", "build-failure"])
    def test_state_commit_has_no_field(self, executor, repo, status, extra, build, code):
        executor._build_cmd = build
        _session_acts(executor, [self._edit], status, report_warnings=["심은 값"], **extra)
        assert _run_step(executor) == code
        assert "report_warnings" not in _head_step2(repo)

    def test_failure_without_tree_change_is_retried(self, executor, repo, capsys):
        # 리포트는 무시되는 build/ 아래라 phases/ 밖 작업 트리는 그대로다 — 그래도 대조 실패는 재시도한다.
        gradle = TestReportCheckInStep._gradle
        calls = _session_acts(executor, [_ok(gradle("failure")), _ok(gradle())], "completed", summary="UI")
        assert executor._execute_single_step(STEP2, "") is True
        assert len(calls) == 2
        assert "재시도하지 않았다" not in capsys.readouterr().out


# ---------------------------------------------------------------------------
# 검사 명령: .claude/harness.json 의 선택 키 commands.check — 빌드·리포트 대조를 지난 뒤 시도마다 한 번 돌린다
# ---------------------------------------------------------------------------

CHECK_ITEM = ('빌드가 통과하면 실행기가 이 검사 커맨드도 돌리고, exit 0 이어야 완료로 확정한다(실행기가 하는 일이다 — '
              '이 세션이 직접 돌릴 의무는 없고, "blocked" 판정은 step 파일 기준 그대로다): ')
SESSION_LINE = ("이 세션의 세션 한도는 시작 뒤 30분이다. 넘으면 실행기가 세션을 끝내고, 재시도 없이 error로 기록된다 — "
                "작업·AC 실행·상태 기록을 모두 이 안에 끝낸다.\n")


def _spec_with_check(check, build="./gradlew build", **extra):
    d = TestHarnessJsonBuildCommand._spec(build=build, **extra)
    d["commands"]["check"] = check
    return d


class TestLoadCheckCommand:
    """commands.check 는 키가 있을 때만 읽고, commands.build 와 같은 규칙을 통과하지 못하면 시작 때 멈춘다."""

    NAME = ".claude/harness.json"

    def _exits(self, executor, capsys):
        with pytest.raises(SystemExit) as e:
            executor._load_build_command()
        assert e.value.code == 1
        return capsys.readouterr().out

    def test_default_is_none(self, executor):
        # run() 없이 머리말·step 을 부르는 기존 시험이 그대로 돈다.
        assert executor._check_cmd is None

    def test_key_absent_no_check(self, executor, tmp_project, capsys):
        TestHarnessJsonBuildCommand._write_json(tmp_project, TestHarnessJsonBuildCommand._spec())
        assert executor._load_build_command() == "./gradlew build"
        assert executor._check_cmd is None
        assert capsys.readouterr().out == ""

    def test_file_absent_exits_no_check(self, executor, tmp_project, capsys):
        (tmp_project / "CLAUDE.md").write_text(_commands_md(FILLED))
        assert self._exits(executor, capsys) == MISSING_SPEC_OUT
        assert executor._check_cmd is None

    def test_value_read_as_is(self, executor, tmp_project, capsys):
        TestHarnessJsonBuildCommand._write_json(tmp_project, _spec_with_check("./gradlew spotlessCheck  # 형식 검사"))
        assert executor._load_build_command() == "./gradlew build"
        assert executor._check_cmd == "./gradlew spotlessCheck  # 형식 검사"
        assert capsys.readouterr().out == ""

    @pytest.mark.parametrize("check,reason", [
        (None, "commands.check 가 비어 있지 않은 문자열이 아니다: null"),
        (1, "commands.check 가 비어 있지 않은 문자열이 아니다: 1"),
        ("", 'commands.check 가 비어 있지 않은 문자열이 아니다: ""'),
        ("   ", 'commands.check 가 비어 있지 않은 문자열이 아니다: "   "'),
        ("./gradlew check\n./gradlew x", 'commands.check 에 줄바꿈이 있다 — 커맨드는 한 줄로 적는다: "./gradlew check\\n./gradlew x"'),
        ("./gradlew check\r", 'commands.check 에 줄바꿈이 있다 — 커맨드는 한 줄로 적는다: "./gradlew check\\r"'),
        ("   # ./gradlew check", "커맨드 없이 주석만 있다:    # ./gradlew check"),
        ("./gradlew {검사 태스크} --info", "placeholder 그대로다: ./gradlew {검사 태스크} --info"),
    ], ids=["null", "number", "empty", "blank", "lf", "cr", "comment", "placeholder"])
    def test_bad_value_exits(self, executor, tmp_project, capsys, check, reason):
        (tmp_project / "CLAUDE.md").write_text(_commands_md(FILLED))  # 옛 블록이 정상이어도 넘어가지 않는다
        TestHarnessJsonBuildCommand._write_json(tmp_project, _spec_with_check(check))
        out = self._exits(executor, capsys)
        assert out == f"  ERROR: {self.NAME} 검사 커맨드를 쓸 수 없다 — {reason}\n  /bootstrap 을 먼저 실행하라.\n"

    def test_build_checked_first(self, executor, tmp_project, capsys):
        TestHarnessJsonBuildCommand._write_json(tmp_project, _spec_with_check(None, build="{빌드}"))
        out = self._exits(executor, capsys)
        assert f"ERROR: {self.NAME} 빌드 커맨드를 쓸 수 없다 — placeholder 그대로다: {{빌드}}" in out
        assert "검사 커맨드" not in out

    def test_bad_value_new_branch_not_created(self, executor, tmp_project, monkeypatch, capsys):
        TestHarnessJsonBuildCommand._write_json(tmp_project, _spec_with_check(""))
        g = _git_init(tmp_project, monkeypatch, ".")
        assert TestStartOnRunBranch._run(executor) == 1
        out = capsys.readouterr().out
        assert f"ERROR: {self.NAME} 검사 커맨드를 쓸 수 없다" in out and "Branch:" not in out
        assert g("branch", "--list", TestStartOnRunBranch.BRANCH) == ""
        assert g("rev-parse", "--abbrev-ref", "HEAD").strip() == "main"


class TestCheckCommandInPrompt:
    """검사 명령이 있을 때만 빌드 커맨드 문장 바로 다음 줄에 한 문장을 잇는다. 없으면 머리말은 그대로다."""

    BUILD_LINE = TestBuildCommandInPrompt.ITEM + "`./gradlew build`\n"

    def test_absent_adds_nothing(self, executor):
        pre = executor._build_preamble("", "")
        assert "검사 커맨드" not in pre
        assert pre.count(self.BUILD_LINE + SESSION_LINE + "\n") == 1

    def test_present_follows_build_line_once(self, executor):
        without = executor._build_preamble("G", "", prev_error="E")
        executor._check_cmd = "./gradlew spotlessCheck  # 형식"
        line = CHECK_ITEM + "`./gradlew spotlessCheck  # 형식`\n"
        pre = executor._build_preamble("G", "", prev_error="E")
        assert pre.count(CHECK_ITEM) == 1
        assert pre.count(self.BUILD_LINE + line + SESSION_LINE + "\n") == 1
        assert pre.replace(line, "", 1) == without  # 문장 하나 말고는 같다


class TestRunCheck:
    """검사 명령은 빌드와 같은 방법으로 돈다(셸·루트·새 그룹·출력 합침·끝 줄). 머리말과 시간 제한은 따로다."""

    def test_pass_returns_none_and_prints(self, executor, tmp_project, capsys):
        (tmp_project / "root-marker").write_text("")
        executor._check_cmd = "test -f root-marker && touch checked"
        assert executor._run_check() is None
        assert (tmp_project / "checked").exists()
        assert capsys.readouterr().out == "  AC 검사: test -f root-marker && touch checked\n"

    def test_fail_returns_exit_code_and_tail(self, executor):
        executor._check_cmd = "for i in $(seq 1 100); do echo line$i; done; echo err >&2; exit 3"
        err = executor._run_check()
        tail = "\n".join([f"line{i}" for i in range(62, 101)] + ["err"])
        assert err == f"AC 검사 실패(exit 3): {executor._check_cmd}\n(출력 101줄 중 마지막 40줄)\n{tail}"

    def test_timeout_kills_child_processes(self, executor, tmp_project):
        executor._check_cmd = "sleep 20 & echo $! > child.pid; wait"
        pid = None
        try:
            with patch.object(ex.StepExecutor, "CHECK_TIMEOUT", 3), patch.object(ex.StepExecutor, "BUILD_TIMEOUT", 60):
                err = executor._run_check()
            pid = int((tmp_project / "child.pid").read_text())
            assert err.startswith(f"AC 검사 시간 초과(3초): {executor._check_cmd}\n")
            assert _wait_until(lambda: not _pid_alive(pid)), f"자식 {pid} 가 남았다"
        finally:
            pid = pid or _read_pid(tmp_project / "child.pid")
            if pid:
                _kill_quietly(pid)

    def test_drain_after_timeout_is_bounded(self, executor, tmp_project):
        executor._check_cmd = (
            f"{sys.executable} -c \"import os,time; os.setsid(); "
            f"open('escaped.pid','w').write(str(os.getpid())); time.sleep(15)\" & wait"
        )
        pid = None
        try:
            t0 = time.monotonic()
            with patch.object(ex.StepExecutor, "CHECK_TIMEOUT", 3), \
                 patch.object(ex.StepExecutor, "DRAIN_TIMEOUT", 0.5):
                err = executor._run_check()
            elapsed = time.monotonic() - t0
            pid = int((tmp_project / "escaped.pid").read_text())
            assert elapsed < 10, f"{elapsed:.1f}초 걸렸다"
            assert err.startswith("AC 검사 시간 초과(3초) — 출력 회수 0.5초 초과, 그룹 밖 프로세스가 파이프를 쥐고 있다: ")
        finally:
            pid = pid or _read_pid(tmp_project / "escaped.pid")
            if pid:
                _kill_quietly(pid)

    def test_interrupt_kills_child_processes(self, tmp_path):
        code = (
            "import sys; sys.path.insert(0, sys.argv[1]); import execute as ex\n"
            "e = ex.StepExecutor.__new__(ex.StepExecutor)\n"
            "e._root = sys.argv[2]; e._check_cmd = 'sleep 20 & echo $! > child.pid; wait'\n"
            "e._run_check()\n"
        )
        p = subprocess.Popen(
            [sys.executable, "-c", code, str(Path(ex.__file__).parent), str(tmp_path)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        pid_file = tmp_path / "child.pid"
        pid = None
        try:
            assert _wait_until(lambda: pid_file.exists() and pid_file.read_text().strip()), "검사가 시작되지 않았다"
            pid = int(pid_file.read_text())
            p.send_signal(signal.SIGINT)
            p.wait(timeout=10)
            assert _wait_until(lambda: not _pid_alive(pid)), f"자식 {pid} 가 남았다"
        finally:
            if p.poll() is None:
                p.kill()
                p.wait()
            pid = pid or _read_pid(pid_file)
            if pid:
                _kill_quietly(pid)


class TestCheckCommandInStep:
    """세션이 completed 를 적고 빌드·리포트 대조를 지난 시도마다 한 번 돈다. 실패는 빌드 실패와 같은 길, 시간 초과는 재시도 없이 error."""

    LOG = "echo ran >> check.log"

    @pytest.fixture
    def run(self, executor):
        executor._commit_step = MagicMock()
        executor._commit_state = MagicMock()
        executor._build_cmd = "true"

        def go(check, actions=(lambda root: None,), step_text="# Step 2: UI\n\nUI를 구현하세요.", **extra):
            executor._check_cmd = check
            (executor._phase_dir / "step2.md").write_text(step_text)
            extra.setdefault("summary", "UI")
            return _session_acts(executor, list(actions), "completed", **extra)
        return go

    @staticmethod
    def _runs(executor):
        p = Path(executor._root) / "check.log"
        return len(p.read_text().splitlines()) if p.exists() else 0

    def test_pass_completes_and_commits(self, executor, run, capsys):
        calls = run(self.LOG)
        assert executor._execute_single_step(STEP2, "") is True
        assert len(calls) == 1 and self._runs(executor) == 1
        out = capsys.readouterr().out
        assert out.index("  AC 빌드: true\n") < out.index(f"  AC 검사: {self.LOG}\n") < out.index("✓ Step 2")
        s = _step2_now(executor)
        assert s["status"] == "completed" and s["summary"] == "UI"
        executor._commit_step.assert_called_once()
        assert calls[0].count(CHECK_ITEM + f"`{self.LOG}`\n") == 1

    def test_absent_prints_nothing(self, executor, run, capsys):
        calls = run(None)
        assert executor._execute_single_step(STEP2, "") is True
        assert len(calls) == 1
        assert "AC 검사" not in capsys.readouterr().out

    def test_failure_every_attempt_marks_error(self, executor, run):
        seen = []
        check = f"{self.LOG}; echo CHECK-BOOM; exit 3"
        calls = run(check, error_message="세션 메모")
        inner = executor._invoke_claude

        def recording(step, preamble, attempt):
            seen.append(_step2_now(executor).get("summary"))
            return inner(step, preamble, attempt)

        executor._invoke_claude = recording
        assert _run_step(executor) == 1
        err = f"AC 검사 실패(exit 3): {check}\nCHECK-BOOM"
        assert len(calls) == ex.StepExecutor.MAX_RETRIES and self._runs(executor) == ex.StepExecutor.MAX_RETRIES
        assert all(err in c for c in calls[1:])  # 다음 시도의 「이전 시도 실패」 칸
        assert seen == [None] * ex.StepExecutor.MAX_RETRIES  # 검사가 실패한 세션의 요약은 넘기지 않는다
        s = _step2_now(executor)
        assert s["status"] == "error"
        assert s["error_message"] == f"[{ex.StepExecutor.MAX_RETRIES}회 시도 후 실패] {err}"
        assert "summary" not in s
        assert executor._commit_step.call_count == 0
        assert executor._commit_state.call_count == 1

    def test_failure_then_pass(self, executor, run, capsys):
        check = "test -f m || { touch m; echo CHECK-BOOM; exit 1; }"
        calls = run(check)
        assert executor._execute_single_step(STEP2, "") is True
        assert len(calls) == 2
        err = f"AC 검사 실패(exit 1): {check}\nCHECK-BOOM"
        assert err in calls[1]
        assert f"↻ Step 2: retry 1/{ex.StepExecutor.MAX_RETRIES} — {err}" in capsys.readouterr().out
        executor._commit_step.assert_called_once()

    def test_timeout_first_attempt_no_retry(self, executor, run):
        calls = run("sleep 20")
        with patch.object(ex.StepExecutor, "CHECK_TIMEOUT", 1):
            assert _run_step(executor) == 1
        assert len(calls) == 1
        s = _step2_now(executor)
        assert s["status"] == "error"
        assert s["error_message"].startswith("AC 검사 시간 초과(1초): sleep 20\n")
        assert "summary" not in s
        assert executor._commit_step.call_count == 0
        assert executor._commit_state.call_count == 1

    def test_timeout_after_failure_ends_there(self, executor, run):
        check = "test -f m || { touch m; exit 1; }; sleep 20"
        calls = run(check)
        with patch.object(ex.StepExecutor, "CHECK_TIMEOUT", 1):
            assert _run_step(executor) == 1
        assert len(calls) == 2
        assert _step2_now(executor)["error_message"].startswith(f"AC 검사 시간 초과(1초): {check}\n")

    def test_not_run_when_build_fails(self, executor, run):
        calls = run(self.LOG)
        executor._build_cmd = "exit 1"
        assert _run_step(executor) == 1
        assert len(calls) == ex.StepExecutor.MAX_RETRIES
        assert self._runs(executor) == 0

    def test_once_per_passing_attempt(self, executor, run):
        calls = run(self.LOG)
        executor._build_cmd = "test -f b || { touch b; exit 1; }"
        assert executor._execute_single_step(STEP2, "") is True
        assert len(calls) == 2 and self._runs(executor) == 1

    def test_not_run_when_session_not_completed(self, executor, run):
        run(self.LOG)
        _session_acts(executor, [lambda root: None], "error", error_message="세션 실패")
        assert _run_step(executor) == 1
        assert self._runs(executor) == 0

    def test_not_run_when_report_fails(self, executor, run):
        calls = run(self.LOG, [TestReportCheckInStep._gradle("failure")], step_text=_ac_md("OrderTest#a"))
        assert _run_step(executor) == 1
        assert len(calls) == ex.StepExecutor.MAX_RETRIES
        assert self._runs(executor) == 0
        assert _step2_now(executor)["error_message"].endswith(TestReportCheckInStep.FAIL)

    def test_runs_on_report_warning_attempt(self, executor, run):
        run(self.LOG, step_text=_ac_md("OrderTest#a"))
        assert executor._execute_single_step(STEP2, "") is True
        assert self._runs(executor) == 1
        assert _step2_now(executor)["report_warnings"] == ["리포트에 없음: OrderTest#a"]

    def test_failure_drops_report_warnings(self, executor, run, capsys):
        run(f"{self.LOG}; exit 1", step_text=_ac_md("OrderTest#a"))
        results = []
        inner = executor._check_reports

        def spy(*a):
            results.append(inner(*a))
            return results[-1]

        executor._check_reports = spy
        assert _run_step(executor) == 1
        assert self._runs(executor) == ex.StepExecutor.MAX_RETRIES
        # 검사가 실패한 시도마다 리포트 대조는 실제로 돌았고 경고를 돌려줬다(건너뛴 것이 아니다).
        assert results == [(None, ["리포트에 없음: OrderTest#a"])] * ex.StepExecutor.MAX_RETRIES
        assert "report_warnings" not in _step2_now(executor)
        out = capsys.readouterr().out
        assert "테스트 리포트 대조 경고" not in out and "테스트 리포트 대조 건너뜀" not in out

    def test_failure_without_tree_change_is_retried(self, executor, run, git_repo, capsys):
        # 세션이 exit 0 으로 끝나고 phases/ 밖을 바꾸지 않았어도 검사 실패는 「변경 없는 실패」가 아니다 — 재시도한다.
        check = f"{self.LOG}; echo CHECK-BOOM; exit 1"
        calls = run(check, [_ok()])
        assert _run_step(executor) == 1
        assert len(calls) == ex.StepExecutor.MAX_RETRIES and self._runs(executor) == ex.StepExecutor.MAX_RETRIES
        s = _step2_now(executor)
        assert s["status"] == "error"
        assert s["error_message"] == f"[{ex.StepExecutor.MAX_RETRIES}회 시도 후 실패] AC 검사 실패(exit 1): {check}\nCHECK-BOOM"
        assert NO_CHANGE not in s["error_message"]
        assert "재시도하지 않았다" not in capsys.readouterr().out

    def test_runs_when_build_has_no_tests(self, executor, run, tmp_project, capsys):
        TestHarnessJsonBuildCommand._write_json(tmp_project, _spec_with_check(self.LOG, build="true", build_status="no-tests"))
        executor._build_cmd = executor._load_build_command()
        calls = _session_acts(executor, [lambda root: None], "completed", summary="UI")
        (executor._phase_dir / "step2.md").write_text(_ac_md("OrderTest#a"))
        assert executor._execute_single_step(STEP2, "") is True
        assert len(calls) == 1 and self._runs(executor) == 1
        out = capsys.readouterr().out
        assert "테스트 리포트 대조 건너뜀" in out and f"  AC 검사: {self.LOG}\n" in out

    def test_crash_in_check_is_not_swallowed(self, executor, run):
        # 리포트 대조의 「예외 → WARN 후 통과」 블록 밖이다 — 검사 명령은 판정이다.
        run(self.LOG, [TestReportCheckInStep._gradle()], step_text=_ac_md("OrderTest#a"))

        def boom():
            raise OSError("검사 중 중단")

        executor._run_check = boom
        with pytest.raises(OSError):
            executor._execute_single_step(STEP2, "")
        assert _step2_now(executor)["status"] == "pending"
        executor._commit_step.assert_not_called()


class TestCheckWritesGradleReport:
    """검사 명령이 build/test-results/<다른 폴더>/ 에 리포트를 쓰고 실패한 뒤, 같은 step 의 다음 시도 리포트 대조가 어떻게 되는지.

    관찰한 동작을 그대로 적는다(고치지 않는다 — 알려진 한계). Gradle 기준 시각이 step 첫 시도 직전이라
    검사 명령이 쓴 파일도 다음 시도에서 읽힌다. 검사 명령은 첫 실행에서만 XML 을 쓰고 exit 1, 그 뒤로는 exit 0.
    ac: 세션(=AC 빌드의 테스트)이 시도마다 build/test-results/test/ 에 쓰는 같은 표기의 기록 — pass 는 매번 통과,
    none 은 쓰지 않음, pass-then-fail 은 첫 시도 통과·그 뒤 실패.
    """

    SCRIPT = textwrap.dedent("""\
        import os, sys, time
        from pathlib import Path
        with open("check.log", "a") as f:
            f.write("ran\\n")
        if Path("check.done").exists():
            sys.exit(0)
        Path("check.done").write_text("")
        p = Path("build/test-results/check/TEST-app.OrderTest.xml")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(Path("check-src.txt").read_text())
        t = time.time_ns()
        os.utime(p, ns=(t, t))
        sys.exit(1)
    """)

    BOTH = ["여러 곳에서 찾음: OrderTest#a (build/test-results/check, build/test-results/test)"]

    @pytest.mark.parametrize("ac,check_kind,calls_n,runs_n,outcome", [
        ("pass", None, 2, 2, ("completed", BOTH)),
        ("pass", "failure", 2, 2, ("completed", BOTH)),
        ("none", None, 2, 2, ("completed", None)),
        ("none", "failure", 3, 1,
         ("error", "AC 테스트 리포트 실패: OrderTest#a (failure, build/test-results/check/TEST-app.OrderTest.xml)")),
        ("pass-then-fail", None, 2, 2, ("completed", BOTH)),
    ], ids=["ac-pass+check-pass", "ac-pass+check-fail", "no-ac+check-pass", "no-ac+check-fail",
            "ac-fails-later+check-pass"])
    def test_next_attempt(self, executor, tmp_project, ac, check_kind, calls_n, runs_n, outcome):
        executor._commit_step = MagicMock()
        executor._commit_state = MagicMock()
        executor._build_cmd = "true"
        (tmp_project / "check.py").write_text(self.SCRIPT)
        (tmp_project / "check-src.txt").write_text(_junit(("app.OrderTest", "a()", check_kind)))
        executor._check_cmd = f"'{sys.executable}' check.py"
        (executor._phase_dir / "step2.md").write_text(_ac_md("OrderTest#a"))
        gradle = TestReportCheckInStep._gradle
        acts = {"pass": [gradle()], "none": [lambda root: None], "pass-then-fail": [gradle(), gradle("failure")]}[ac]
        calls = _session_acts(executor, acts, "completed", summary="UI")
        status, detail = outcome
        if status == "completed":
            assert executor._execute_single_step(STEP2, "") is True
            s = _step2_now(executor)
            assert s.get("report_warnings") == detail
        else:
            assert _run_step(executor) == 1
            s = _step2_now(executor)
            assert s["error_message"] == f"[{ex.StepExecutor.MAX_RETRIES}회 시도 후 실패] {detail}"
        assert s["status"] == status
        assert len(calls) == calls_n
        assert len((tmp_project / "check.log").read_text().splitlines()) == runs_n
        assert "AC 검사 실패(exit 1)" in calls[1]


class TestCheckChangesCommitted:
    """검사 명령이 exit 0 이고 작업 트리를 바꿨으면 그 변경도 step 커밋에 들어간다(막지 않는다)."""

    def test_check_output_in_step_commit(self, executor, git_repo, tmp_project):
        _seed(git_repo, tmp_project, {".gitignore": "build/\ntarget/\n", A_SRC: "class A {}\n"})
        executor._build_cmd = "true"
        executor._check_cmd = "echo formatted > formatted.txt"
        _session_acts(executor, [lambda root: _write(root, A_SRC, "class A { int x; }\n")], "completed", summary="UI")
        assert executor._execute_single_step(STEP2, "") is True
        subjects = git_repo("log", "--format=%s").splitlines()
        assert SUCCESS_MSG in subjects
        sha = git_repo("log", "--format=%H", "--grep", SUCCESS_MSG, "--fixed-strings", "-n", "1").strip()
        files = git_repo("show", "--name-only", "--format=", sha).split()
        assert "formatted.txt" in files and A_SRC in files


# ---------------------------------------------------------------------------
# 시도별 사용량 기록(관찰용 — 판정에 쓰지 않는다)
# ---------------------------------------------------------------------------

def _result_json(session_id="sess-1", drop=(), **over):
    """claude -p --output-format json 결과 꼴. drop 의 최상위 키는 뺀다."""
    data = {
        "type": "result", "subtype": "success", "permission_denials": [],
        "num_turns": 18, "duration_ms": 47321, "total_cost_usd": 0.7213, "session_id": session_id,
        "usage": {"input_tokens": 20, "cache_creation_input_tokens": 66383,
                  "cache_read_input_tokens": 570280, "output_tokens": 3654},
        "modelUsage": {"claude-opus-5-5": {"costUSD": 0.7213}},
    }
    data.update(over)
    for k in drop:
        data.pop(k)
    return json.dumps(data)


USAGE_1 = {
    "models": ["claude-opus-5-5"], "num_turns": 18, "duration_ms": 47321,
    "input_tokens": 20, "cache_creation_input_tokens": 66383, "cache_read_input_tokens": 570280,
    "output_tokens": 3654, "total_cost_usd": 0.7213, "session_id": "sess-1",
}
USAGE_LINE = "  사용량: claude-opus-5-5 · 18턴 · 47초 · 입력 20 / 캐시쓰기 66383 / 캐시읽기 570280 / 출력 3654 · $0.72"
USAGE_WARN = "  WARN: 사용량을 읽지 못했다"


class TestAttemptUsage:
    """시도마다 결과 JSON 의 사용량을 화면 한 줄과 시도별 출력 파일에 남긴다. index.json 에는 넣지 않는다."""

    @staticmethod
    def _run(executor, stdouts, build="true"):
        outs = iter(stdouts)
        argvs = []

        def fake(cmd, **kw):
            if cmd[0] != "claude":
                return _REAL_POPEN(cmd, **kw)
            return _popen_session(executor, next(outs), argvs)(cmd, **kw)

        executor._commit_step = MagicMock()
        executor._build_cmd = build
        with patch("subprocess.Popen", side_effect=fake):
            assert executor._execute_single_step({"step": 2, "name": "ui"}, "") is True
        return argvs

    @staticmethod
    def _read(executor, name):
        return json.loads((executor._phase_dir / name).read_text(encoding="utf-8"))

    def test_summary_line_and_files(self, executor, capsys):
        self._run(executor, [_result_json()])
        out = capsys.readouterr().out
        assert USAGE_LINE + "\n" in out
        assert USAGE_WARN not in out
        assert self._read(executor, "step2-attempt1-output.json")["usage"] == USAGE_1
        assert self._read(executor, "step2-output.json") == self._read(executor, "step2-attempt1-output.json")
        index_text = executor._index_file.read_text(encoding="utf-8")
        assert "sess-1" not in index_text and "usage" not in index_text and "total_cost_usd" not in index_text

    def test_two_attempts_keep_both_files(self, executor, capsys):
        argvs = self._run(executor, [_result_json("sess-1"), _result_json("sess-2")],
                          build="test -f marker || { touch marker; exit 1; }")
        assert len(argvs) == 2
        assert self._read(executor, "step2-attempt1-output.json")["usage"]["session_id"] == "sess-1"
        assert self._read(executor, "step2-attempt2-output.json")["usage"]["session_id"] == "sess-2"
        assert self._read(executor, "step2-output.json")["usage"]["session_id"] == "sess-2"
        assert capsys.readouterr().out.count("  사용량: ") == 2

    def test_first_attempt_removes_stale_attempt_files_of_this_step_only(self, executor):
        d = executor._phase_dir
        for name in ("step2-attempt2-output.json", "step2-attempt3-output.json",
                     "step1-attempt1-output.json", "step20-attempt1-output.json"):
            (d / name).write_text("{}")
        self._run(executor, [_result_json()])
        assert sorted(p.name for p in d.glob("step2-attempt*-output.json")) == ["step2-attempt1-output.json"]
        assert (d / "step1-attempt1-output.json").exists()
        assert (d / "step20-attempt1-output.json").exists()

    @pytest.mark.parametrize("stdout", [
        "not json",
        "[1]",
        _result_json(drop=("total_cost_usd",)),
        _result_json(drop=("usage",)),
        _result_json(modelUsage=["claude-opus-5-5"]),
        _result_json(usage={"input_tokens": 20, "cache_creation_input_tokens": 1,
                            "cache_read_input_tokens": 1, "output_tokens": "3654"}),
    ], ids=["not-json", "not-object", "no-cost", "no-usage", "models-not-object", "token-not-int"])
    def test_unreadable_usage_warns_once_and_continues(self, executor, capsys, stdout):
        self._run(executor, [stdout])
        out = capsys.readouterr().out
        assert out.count(USAGE_WARN) == 1
        assert "  사용량: " not in out
        assert self._read(executor, "step2-output.json")["usage"] is None
        assert json.loads(executor._index_file.read_text())["steps"][2]["status"] == "completed"

    def test_timeout_does_not_read_usage(self, executor, capsys):
        proc = _fake_popen("")
        proc.communicate.side_effect = [subprocess.TimeoutExpired("claude", 1), ("", "")]
        with patch("subprocess.Popen", return_value=proc), patch.object(ex.StepExecutor, "_kill_group"):
            out = executor._invoke_claude({"step": 2, "name": "ui"}, "PRE\n", 1)
        assert out["usage"] is None
        assert "사용량" not in capsys.readouterr().out

    def test_old_cli_does_not_read_usage(self, executor, tmp_path, monkeypatch, capsys):
        TestOldClaudeCli._claude_failing_with(tmp_path, monkeypatch, "error: unknown option '--permission-prompts'")
        executor._commit_state = MagicMock()
        executor._build_cmd = "true"
        with pytest.raises(SystemExit) as e:
            executor._execute_single_step({"step": 2, "name": "ui"}, "")
        assert e.value.code == 1
        assert "사용량" not in capsys.readouterr().out
        assert self._read(executor, "step2-attempt1-output.json")["usage"] is None


# ---------------------------------------------------------------------------
# 빌드·검사 출력 잘림 표시
# ---------------------------------------------------------------------------

class TestTailCutMarker:
    """출력이 BUILD_TAIL_LINES 보다 길 때만 꼬리 앞에 「(출력 N줄 중 마지막 40줄)」 한 줄을 붙인다."""

    @staticmethod
    def _cmd(n):
        return f"for i in $(seq 1 {n}); do echo line$i; done; exit 3"

    @pytest.mark.parametrize("kind", ["build", "check"])
    def test_40_lines_no_marker(self, executor, kind):
        cmd = self._cmd(40)
        tail = "\n".join(f"line{i}" for i in range(1, 41))
        if kind == "build":
            executor._build_cmd = cmd
            assert executor._run_build() == f"AC 빌드 실패(exit 3): {cmd}\n{tail}"
        else:
            executor._check_cmd = cmd
            assert executor._run_check() == f"AC 검사 실패(exit 3): {cmd}\n{tail}"

    @pytest.mark.parametrize("kind", ["build", "check"])
    def test_41_lines_marker_and_last_40(self, executor, kind):
        cmd = self._cmd(41)
        tail = "\n".join(f"line{i}" for i in range(2, 42))
        if kind == "build":
            executor._build_cmd = cmd
            assert executor._run_build() == f"AC 빌드 실패(exit 3): {cmd}\n(출력 41줄 중 마지막 40줄)\n{tail}"
        else:
            executor._check_cmd = cmd
            assert executor._run_check() == f"AC 검사 실패(exit 3): {cmd}\n(출력 41줄 중 마지막 40줄)\n{tail}"


# ---------------------------------------------------------------------------
# index 의 status·step 번호 검사 — 시작 때와 실행 루프의 매 바퀴
# ---------------------------------------------------------------------------

def _completion_repo(executor, tmp_project, monkeypatch):
    """step 0·1 은 검증까지 끝났고(completed_at) step 2·3 이 pending 인 실제 저장소."""
    idx = json.loads(executor._index_file.read_text())
    for s in idx["steps"][:2]:
        s["completed_at"] = "2026-01-01T00:00:00+09:00"
    idx["steps"].append({"step": 3, "name": "api", "status": "pending"})
    executor._index_file.write_text(json.dumps(idx, ensure_ascii=False))
    executor._total = 4
    executor._build_cmd = "true"
    return _git_init(tmp_project, monkeypatch, ".")


def _go_all(executor):
    try:
        executor._execute_all_steps("")
        executor._finalize()
    except SystemExit as e:
        return e.code
    return 0


class TestStatusCheckAtStart:
    """status 가 pending·completed·error·blocked 넷 밖이거나 없으면 세션을 띄우기 전에 ERROR 로 멈춘다."""

    def _make(self, tmp_project, steps):
        return TestCheckBlockers()._make_executor_with_steps(tmp_project, steps)

    @pytest.mark.parametrize("value", ["in_progress", "skipped", "Pending", "", None, 3])
    def test_unknown_status_exits_1(self, tmp_project, capsys, value):
        inst = self._make(tmp_project, [
            {"step": 0, "name": "a", "status": "completed"},
            {"step": 1, "name": "b", "status": value},
            {"step": 2, "name": "c", "status": "pending"},
        ])
        with pytest.raises(SystemExit) as e:
            inst._check_blockers()
        assert e.value.code == 1
        out = capsys.readouterr().out
        assert "ERROR: Step 1 (b) 의 status" in out
        assert "pending·completed·error·blocked 중 하나여야 한다" in out
        assert json.dumps(value, ensure_ascii=False) in out

    def test_missing_status_exits_1(self, tmp_project, capsys):
        inst = self._make(tmp_project, [
            {"step": 0, "name": "a", "status": "completed"},
            {"step": 1, "name": "b"},
        ])
        with pytest.raises(SystemExit) as e:
            inst._check_blockers()
        assert e.value.code == 1
        assert "ERROR: Step 1 (b) 에 status 가 없다" in capsys.readouterr().out

    def test_blocked_before_unknown_exits_2(self, tmp_project):
        inst = self._make(tmp_project, [
            {"step": 0, "name": "a", "status": "blocked", "blocked_reason": "x"},
            {"step": 1, "name": "b", "status": "in_progress"},
        ])
        with pytest.raises(SystemExit) as e:
            inst._check_blockers()
        assert e.value.code == 2

    def test_unknown_before_blocked_exits_1(self, tmp_project, capsys):
        inst = self._make(tmp_project, [
            {"step": 0, "name": "a", "status": "in_progress"},
            {"step": 1, "name": "b", "status": "blocked", "blocked_reason": "x"},
        ])
        with pytest.raises(SystemExit) as e:
            inst._check_blockers()
        assert e.value.code == 1
        assert "blocked." not in capsys.readouterr().out

    def test_run_stops_before_session_and_branch(self, executor, tmp_project, monkeypatch, capsys):
        idx = json.loads(executor._index_file.read_text())
        idx["steps"][2]["status"] = "in_progress"
        executor._index_file.write_text(json.dumps(idx, ensure_ascii=False))
        g = TestStartOnRunBranch._repo(tmp_project, monkeypatch)
        before = executor._index_file.read_text()
        executor._load_guardrails = lambda: ""
        executor._invoke_claude = MagicMock()
        with pytest.raises(SystemExit) as e:
            executor.run()
        assert e.value.code == 1
        executor._invoke_claude.assert_not_called()
        TestStartOnRunBranch()._no_branch(g)
        assert executor._index_file.read_text() == before
        assert "ERROR: Step 2 (ui) 의 status" in capsys.readouterr().out


class TestStatusCheckInLoop:
    """세션이 다른 step 의 status 를 바꾸면 다음 step 을 돌리기 전에 멈춘다. 완료 처리·상위 index 갱신을 하지 않는다."""

    @pytest.fixture
    def repo(self, executor, top_index, tmp_project, monkeypatch):
        return _completion_repo(executor, tmp_project, monkeypatch)

    @staticmethod
    def _session_sets_step3(executor, change):
        def act(root):
            _write(root, "src/S.java", "class S {}\n")
            idx = json.loads(executor._index_file.read_text())
            change(idx["steps"][3])
            executor._index_file.write_text(json.dumps(idx, ensure_ascii=False))
        return _session_acts(executor, [act], "completed", summary="요약")

    @pytest.mark.parametrize("value", ["in_progress", "skipped"])
    def test_non_completed_left_is_not_phase_done(self, executor, repo, top_index, capsys, value):
        calls = self._session_sets_step3(executor, lambda s: s.update(status=value))
        top_before = top_index.read_text()
        assert _go_all(executor) == 1
        out = capsys.readouterr().out
        assert len(calls) == 1
        assert "All steps completed!" not in out
        assert f'ERROR: Step 3 (api) 의 status 가 "{value}" 이다' in out
        assert "[ABC-1234] phase 완료" not in repo("log", "--format=%s").splitlines()
        assert "completed_at" not in json.loads(executor._index_file.read_text())
        assert top_index.read_text() == top_before
        assert json.loads(executor._index_file.read_text())["steps"][3]["status"] == value

    def test_missing_status_mid_run(self, executor, repo, capsys):
        calls = self._session_sets_step3(executor, lambda s: s.pop("status"))
        assert _go_all(executor) == 1
        assert len(calls) == 1
        assert "ERROR: Step 3 (api) 에 status 가 없다" in capsys.readouterr().out

    def test_blocked_set_by_session_on_other_step(self, executor, repo, capsys):
        calls = self._session_sets_step3(executor, lambda s: s.update(status="blocked", blocked_reason="키"))
        assert _go_all(executor) == 2
        assert len(calls) == 1
        assert "Step 3 (api) blocked." in capsys.readouterr().out

    def test_all_completed_still_finishes(self, executor, repo, top_index):
        _session_acts(executor, [lambda root: _write(root, "src/S.java", "class S {}\n")], "completed", summary="요약")
        assert _go_all(executor) == 0
        assert repo("log", "-1", "--format=%s").strip() == "[ABC-1234] phase 완료"
        assert json.loads(top_index.read_text())["phases"][0]["status"] == "completed"


class TestDuplicateStepNumber:
    """같은 step 번호가 두 번 나오면 status 검사보다 먼저, 세션·브랜치 전에 멈춘다."""

    def _make(self, tmp_project, steps):
        return TestCheckBlockers()._make_executor_with_steps(tmp_project, steps)

    def test_duplicate_exits_1(self, tmp_project, capsys):
        inst = self._make(tmp_project, [
            {"step": 0, "name": "a", "status": "completed"},
            {"step": 1, "name": "b", "status": "pending"},
            {"step": 1, "name": "c", "status": "pending"},
        ])
        with pytest.raises(SystemExit) as e:
            inst._check_blockers()
        assert e.value.code == 1
        assert "ERROR: 겹친 step 번호: 1" in capsys.readouterr().out

    def test_int_and_str_stops_at_structure(self, tmp_project, capsys):
        # 문자열 번호는 겹침 검사 전에 구조 검사에서 멈춘다.
        inst = self._make(tmp_project, [
            {"step": 0, "name": "a", "status": "pending"},
            {"step": "0", "name": "b", "status": "pending"},
        ])
        with pytest.raises(SystemExit) as e:
            inst._check_blockers()
        assert e.value.code == 1
        assert '  ERROR: steps[1] 의 step 이 정수가 아니다: "0"\n' in capsys.readouterr().out

    def test_duplicate_wins_over_blocked(self, tmp_project):
        inst = self._make(tmp_project, [
            {"step": 0, "name": "a", "status": "blocked", "blocked_reason": "x"},
            {"step": 0, "name": "b", "status": "pending"},
        ])
        with pytest.raises(SystemExit) as e:
            inst._check_blockers()
        assert e.value.code == 1

    def test_run_stops_before_session_and_branch(self, executor, tmp_project, monkeypatch, capsys):
        idx = json.loads(executor._index_file.read_text())
        idx["steps"].append({"step": 2, "name": "ui2", "status": "pending"})
        executor._index_file.write_text(json.dumps(idx, ensure_ascii=False))
        g = TestStartOnRunBranch._repo(tmp_project, monkeypatch)
        before = executor._index_file.read_text()
        executor._load_guardrails = lambda: ""
        executor._invoke_claude = MagicMock()
        with pytest.raises(SystemExit) as e:
            executor.run()
        assert e.value.code == 1
        executor._invoke_claude.assert_not_called()
        TestStartOnRunBranch()._no_branch(g)
        assert executor._index_file.read_text() == before
        assert "ERROR: 겹친 step 번호: 2" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# commit_format 형식 오류·쓸 수 없는 결과 → WARN + 기본 형식
# ---------------------------------------------------------------------------

BAD_COMMIT_FORMATS = [
    "[{ticket] {message}",   # ValueError
    "{ticket.x} {message}",  # AttributeError
    "{ticket:d} {message}",  # ValueError
    "{ticket[a]} {message}",  # TypeError
    None, 123, [],
    "\u0000{message}",        # NUL 이 든 결과
    "{message:.0s}",          # 빈 결과
    "   ",                    # 공백뿐인 결과
    "",                       # 빈 형식
]


class TestCommitFormatErrors:

    @pytest.mark.parametrize("fmt", BAD_COMMIT_FORMATS)
    def test_falls_back_with_warn(self, tmp_project, capsys, fmt):
        inst = TestGitConfig()._make(tmp_project, {"commit_format": fmt})
        assert inst._commit_msg("수정") == "[ABC-1234] 수정"
        out = capsys.readouterr().out
        assert out.count("WARN: commit_format") == 1

    @pytest.mark.parametrize("fmt", ["{ticket:d} {message}", None, "\u0000{message}", "{message:.0s}"])
    def test_blocked_state_commit_made(self, executor, git_repo, fmt):
        executor._commit_format = fmt
        _session_does(executor, "blocked", blocked_reason="API 키")
        assert _run_step(executor) == 2
        assert "[ABC-1234] step 2 ui 중단 기록" in git_repo("log", "--format=%s").splitlines()

    def test_completion_commits_use_default(self, executor, top_index, tmp_project, monkeypatch):
        g = _completion_repo(executor, tmp_project, monkeypatch)
        executor._commit_format = "{ticket:d} {message}"
        n = []

        def act(root):
            n.append(1)
            _write(root, f"src/S{len(n)}.java", "class S {}\n")
        _session_acts(executor, [act], "completed", summary="요약")
        assert _go_all(executor) == 0
        subjects = g("log", "--format=%s").splitlines()
        for s in ["[ABC-1234] step 2 ui", "[ABC-1234] step 3 api", "[ABC-1234] phase 완료"]:
            assert s in subjects


# ---------------------------------------------------------------------------
# phase 폴더 이름 — phases/ 바로 아래 한 단계. 끝의 / 하나는 뗀다.
# ---------------------------------------------------------------------------

class TestPhaseDirName:

    @pytest.mark.parametrize("name", ["grp/T-1", "/", "", ".", "..", "./ABC-1234", "ABC-1234//", "ABC-1234/."])
    def test_bad_name_exits_1(self, tmp_project, phase_dir, capsys, name):
        grp = tmp_project / "phases" / "grp" / "T-1"  # 폴더가 실제로 있어도 멈춘다
        grp.mkdir(parents=True)
        (grp / "index.json").write_text(json.dumps({"phase": "T-1", "steps": []}))
        with patch.object(ex, "ROOT", tmp_project):
            with pytest.raises(SystemExit) as e:
                ex.StepExecutor(name)
        assert e.value.code == 1
        assert "phases/ 바로 아래 한 단계" in capsys.readouterr().out

    def test_absolute_path_exits_1(self, tmp_project, phase_dir, capsys):
        with patch.object(ex, "ROOT", tmp_project):
            with pytest.raises(SystemExit) as e:
                ex.StepExecutor(str(phase_dir))
        assert e.value.code == 1
        assert "phases/ 바로 아래 한 단계" in capsys.readouterr().out

    def test_trailing_slash_same_as_plain(self, tmp_project, phase_dir, top_index):
        idx = json.loads((phase_dir / "index.json").read_text())
        idx.pop("phase")  # phase 이름도 폴더 이름에서 온다
        (phase_dir / "index.json").write_text(json.dumps(idx))
        with patch.object(ex, "ROOT", tmp_project):
            inst = ex.StepExecutor("ABC-1234/")
        assert inst._phase_dir_name == "ABC-1234"
        assert inst._phase_name == "ABC-1234"
        assert inst._phase_dir == tmp_project / "phases" / "ABC-1234"
        inst._update_top_index("completed")
        assert json.loads(top_index.read_text())["phases"][0]["status"] == "completed"


class TestDeepOutputNotCommitted:
    """무시 규칙이 없어도 phases/ 아래 어느 깊이의 세션 출력 파일도 실행기 커밋에 들어가지 않는다."""

    DEEP = "phases/grp/OLD/step0-output.json"

    def test_step_and_phase_commits(self, executor, tmp_project, monkeypatch):
        g = _git_init(tmp_project, monkeypatch, ".")
        _write(tmp_project, self.DEEP, "{}")
        _write(tmp_project, "phases/grp/OLD/index.json", "{}")
        _write(tmp_project, "src/Ui.java", "class Ui {}\n")
        _write(tmp_project, "src/step1-output.json", "{}")  # phases/ 밖은 세션 출력이 아니다 — 커밋된다
        _write(tmp_project, "phases/step9-output.json", "{}")  # phases/ 바로 아래도 뺀다
        (executor._phase_dir / "step2-output.json").write_text("{}")
        idx = json.loads(executor._index_file.read_text())
        idx["steps"][2]["status"] = "completed"
        executor._index_file.write_text(json.dumps(idx, ensure_ascii=False))
        g("add", "-A")  # 세션이 해 둔 stage 도 내린다
        executor._commit_step(2, "ui")
        executor._finalize()
        committed = _committed_files(g)
        assert "src/Ui.java" in committed
        assert "phases/grp/OLD/index.json" in committed
        assert self.DEEP not in committed
        assert "phases/ABC-1234/step2-output.json" not in committed
        assert (tmp_project / self.DEEP).exists()
        assert "src/step1-output.json" in committed
        assert "phases/step9-output.json" not in committed

    def test_guidance_command_unstages_every_depth(self, executor, tmp_project, monkeypatch, capsys):
        """멈춤 안내가 알려 주는 내리기 명령을 그대로 돌리면 어느 깊이의 출력 파일도 stage 에서 빠진다."""
        g = _git_init(tmp_project, monkeypatch, ".")
        for rel in ["phases/step9-output.json", "phases/ABC-1234/step2-output.json", self.DEEP]:
            _write(tmp_project, rel, "{}")
        _write(tmp_project, "src/Ui.java", "class Ui {}\n")
        _write(tmp_project, "phases/grp/OLD/index.json", "{}")
        g("add", "-A")
        with pytest.raises(SystemExit):
            executor._git_ok(MagicMock(returncode=1, stderr="x"), "코드 커밋", 2, "m")
        out = capsys.readouterr().out
        cmd = out.split("`git reset -q HEAD -- ")[1].split("`")[0]
        assert cmd == "':(glob)phases/**/step*-output.json'"
        subprocess.run(f"git reset -q HEAD -- {cmd}", shell=True, cwd=tmp_project, check=True)
        # 출력 파일만 빠지고 다른 staged 파일은 staged 로 남는다.
        assert g("diff", "--cached", "--name-only").split() == ["phases/grp/OLD/index.json", "src/Ui.java"]


# ---------------------------------------------------------------------------
# index 구조 검사 — steps 는 리스트, 항목은 객체, step 은 bool 아닌 정수. 구조 → 겹침 → status 순서.
# ---------------------------------------------------------------------------

FIX_LINE = "  phases/test-phase/index.json 을 고친 뒤 다시 실행하라.\n"


class TestIndexStructureAtStart:

    @staticmethod
    def _make_raw(tmp_project, index):
        inst = TestCheckBlockers()._make_executor_with_steps(tmp_project, [])
        inst._index_file.write_text(json.dumps(index))
        steps = index.get("steps")
        inst._total = len(steps) if isinstance(steps, list) else 0  # 머리 줄의 수와 같게 — 「Steps:」 줄을 찍지 않는다
        return inst

    def _stops(self, tmp_project, capsys, index, line):
        inst = self._make_raw(tmp_project, index)
        with pytest.raises(SystemExit) as e:
            inst._check_blockers()
        assert e.value.code == 1
        out = capsys.readouterr().out
        assert line + "\n" + FIX_LINE in out
        return out

    @pytest.mark.parametrize("index", [{"steps": {}}, {"steps": ""}, {"steps": None}, {"phase": "x"}],
                             ids=["dict", "str", "null", "missing"])
    def test_steps_not_list(self, tmp_project, capsys, index):
        self._stops(tmp_project, capsys, index, "  ERROR: steps 가 리스트가 아니다.")

    def test_item_not_object(self, tmp_project, capsys):
        self._stops(tmp_project, capsys, {"steps": [None]}, "  ERROR: steps[0] 가 객체가 아니다.")

    def test_item_without_step(self, tmp_project, capsys):
        self._stops(tmp_project, capsys, {"steps": [
            {"step": 0, "name": "a", "status": "completed"},
            {"step": 1, "name": "b", "status": "completed"},
            {"name": "c", "status": "pending"},
        ]}, "  ERROR: steps[2] 에 step 이 없다.")

    @pytest.mark.parametrize("second, shown", [("0", '"0"'), (False, "false"), (3.0, "3.0"), (None, "null")],
                             ids=["str", "false", "float", "null"])
    def test_step_not_int(self, tmp_project, capsys, second, shown):
        first = 3 if second == 3.0 else 0
        self._stops(tmp_project, capsys, {"steps": [
            {"step": first, "name": "a", "status": "pending"},
            {"step": second, "name": "b", "status": "pending"},
        ]}, f"  ERROR: steps[1] 의 step 이 정수가 아니다: {shown}")

    def test_structure_before_blocked(self, tmp_project, capsys):
        self._stops(tmp_project, capsys, {"steps": [
            {"step": 0, "name": "a", "status": "blocked", "blocked_reason": "x"},
            {"step": True, "name": "b", "status": "pending"},
        ]}, "  ERROR: steps[1] 의 step 이 정수가 아니다: true")

    def test_empty_list_unchanged(self, tmp_project):
        inst = self._make_raw(tmp_project, {"steps": []})
        inst._check_blockers()  # 멈추지 않는다

    @pytest.mark.parametrize("status, code", [("error", 1), ("blocked", 2)])
    def test_error_blocked_without_name(self, tmp_project, capsys, status, code):
        inst = self._make_raw(tmp_project, {"steps": [{"step": 0, "status": status}]})
        with pytest.raises(SystemExit) as e:
            inst._check_blockers()
        assert e.value.code == code
        assert "Step 0 (None)" in capsys.readouterr().out

    @pytest.mark.parametrize("index", [{"steps": None}, {"phase": "x"}], ids=["null", "missing"])
    def test_init_does_not_crash(self, tmp_project, capsys, index):
        """index 를 읽는 __init__ 은 죽지 않고, 시작 전 검사가 ERROR 로 멈춘다."""
        d = tmp_project / "phases" / "P-1"
        d.mkdir()
        (d / "index.json").write_text(json.dumps(index))
        with patch.object(ex, "ROOT", tmp_project):
            inst = ex.StepExecutor("P-1")
        with pytest.raises(SystemExit) as e:
            inst._check_blockers()
        assert e.value.code == 1
        assert "  ERROR: steps 가 리스트가 아니다.\n  phases/P-1/index.json 을 고친 뒤 다시 실행하라.\n" \
            in capsys.readouterr().out

    @pytest.mark.parametrize("steps", [
        {},
        [{"step": 0, "name": "a", "status": "pending"}, {"step": False, "name": "b", "status": "pending"}],
    ], ids=["steps-dict", "0-and-false"])
    def test_run_stops_before_session(self, executor, tmp_project, monkeypatch, capsys, steps):
        idx = json.loads(executor._index_file.read_text())
        idx["steps"] = steps
        executor._index_file.write_text(json.dumps(idx, ensure_ascii=False))
        (executor._phase_dir / "step0.md").write_text("# s0\n")
        g = TestStartOnRunBranch._repo(tmp_project, monkeypatch)
        executor._load_guardrails = lambda: ""
        executor._invoke_claude = MagicMock()
        with pytest.raises(SystemExit) as e:
            executor.run()
        assert e.value.code == 1
        executor._invoke_claude.assert_not_called()
        TestStartOnRunBranch()._no_branch(g)
        out = capsys.readouterr().out
        assert "All steps completed!" not in out and "  ERROR: steps" in out


class TestIndexCheckInLoop:
    """세션이 다른 step 을 error 로 바꾸거나 번호를 겹치게·정수가 아니게 바꾸면 다음 step 전에 멈춘다."""

    @pytest.fixture
    def repo(self, executor, top_index, tmp_project, monkeypatch):
        return _completion_repo(executor, tmp_project, monkeypatch)

    def _go(self, executor, change):
        calls = TestStatusCheckInLoop._session_sets_step3(executor, change)
        code = _go_all(executor)
        assert len(calls) == 1
        return code

    def test_error_on_other_step(self, executor, repo, top_index, capsys):
        top_before = top_index.read_text()
        assert self._go(executor, lambda s: s.update(status="error", error_message="깨짐")) == 1
        out = capsys.readouterr().out
        assert "Step 3 (api) failed." in out and "깨짐" in out
        assert top_index.read_text() == top_before
        assert "[ABC-1234] phase 완료" not in repo("log", "--format=%s").splitlines()

    # --- 세션 직후 구조·겹침 검사: 실행기가 겹친 항목에 값을 쓰거나 빌드·커밋하기 전에 멈춘다 ---

    @staticmethod
    def _session_renumbers(executor, other_pos, new_num, calls):
        """세션 흉내: 자기 항목만(자리로 찾는다) completed 로 적고, other_pos 자리 항목의 번호를 new_num 으로 바꾼다."""
        def fake_invoke(step, preamble, attempt):
            calls.append(step["step"])
            _write(Path(executor._root), f"src/S{len(calls)}.java", "class S {}\n")
            idx = json.loads(executor._index_file.read_text())
            own = next(i for i, s in enumerate(idx["steps"]) if s["step"] == step["step"])
            idx["steps"][own].update(status="completed", summary="요약")
            idx["steps"][other_pos]["step"] = new_num
            executor._index_file.write_text(json.dumps(idx, ensure_ascii=False))
            return {}
        executor._invoke_claude = fake_invoke

    @staticmethod
    def _count_builds(executor):
        builds = []
        real = executor._run_build

        def counted():
            builds.append(1)
            return real()
        executor._run_build = counted
        return builds

    def _stopped_untouched(self, executor, g, commits_before, builds, pos, out, line):
        assert line + "\n  phases/ABC-1234/index.json 을 고친 뒤 다시 실행하라.\n" in out
        other = json.loads(executor._index_file.read_text())["steps"][pos]
        assert other["status"] != "completed" and "completed_at" not in other
        assert g("log", "--format=%s").splitlines() == commits_before  # 코드·산출물 기록 커밋 없음
        assert builds == []

    def test_duplicate_made_by_session(self, executor, repo, top_index, capsys):
        top_before = top_index.read_text()
        commits_before = repo("log", "--format=%s").splitlines()
        calls = []
        self._session_renumbers(executor, 3, 2, calls)
        builds = self._count_builds(executor)
        assert _go_all(executor) == 1
        assert calls == [2]
        out = capsys.readouterr().out
        assert "ERROR: 겹친 step 번호: 2" in out
        assert top_index.read_text() == top_before
        self._stopped_untouched(executor, repo, commits_before, builds, 3, out,
                                "  ERROR: 겹친 step 번호: 2 — step 번호는 index 안에서 하나씩이어야 한다.")

    def test_rerun_after_fixing_number(self, executor, repo, capsys):
        """_go_all 로 돌아 run() 의 작업 트리 검사를 거치지 않는다."""
        calls = []
        self._session_renumbers(executor, 3, 2, calls)
        assert _go_all(executor) == 1
        idx = json.loads(executor._index_file.read_text())
        idx["steps"][3]["step"] = 3  # 사용자가 번호만 고친다
        executor._index_file.write_text(json.dumps(idx, ensure_ascii=False))
        capsys.readouterr()
        calls2 = []

        def act(root):
            _write(root, "src/Again.java", f"class A{len(calls2)} {{}}\n")
        _session_acts(executor, [act], "completed", summary="요약")
        orig = executor._invoke_claude

        def recorded(step, preamble, attempt):
            calls2.append(step["step"])
            return orig(step, preamble, attempt)
        executor._invoke_claude = recorded
        assert _go_all(executor) == 0
        # 멈췄던 step 2 는 completed_at 이 없어 다시 돌고, 번호를 고친 step 3 도 실제로 돈다.
        assert calls2 == [2, 3]
        steps = json.loads(executor._index_file.read_text())["steps"]
        assert all(s["status"] == "completed" and "completed_at" in s for s in steps)

    @pytest.mark.parametrize("new_num, shown", [(False, "false"), (0.0, "0.0")], ids=["false", "0.0"])
    def test_renumber_to_false_or_float(self, executor, tmp_project, monkeypatch, capsys, new_num, shown):
        idx = json.loads(executor._index_file.read_text())
        idx["steps"] = [{"step": 0, "name": "setup", "status": "pending"},
                        {"step": 1, "name": "core", "status": "pending"}]
        executor._index_file.write_text(json.dumps(idx, ensure_ascii=False))
        executor._build_cmd = "true"
        g = _git_init(tmp_project, monkeypatch, ".")
        commits_before = g("log", "--format=%s").splitlines()
        calls = []
        self._session_renumbers(executor, 1, new_num, calls)
        builds = self._count_builds(executor)
        assert _go_all(executor) == 1
        assert calls == [0]
        self._stopped_untouched(executor, g, commits_before, builds, 1, capsys.readouterr().out,
                                f"  ERROR: steps[1] 의 step 이 정수가 아니다: {shown}")

    def test_steps_not_list_after_session(self, executor, repo, capsys):
        calls = []

        def fake_invoke(step, preamble, attempt):
            calls.append(step["step"])
            idx = json.loads(executor._index_file.read_text())
            idx["steps"] = {}
            executor._index_file.write_text(json.dumps(idx, ensure_ascii=False))
            return {}
        executor._invoke_claude = fake_invoke
        commits_before = repo("log", "--format=%s").splitlines()
        builds = self._count_builds(executor)
        assert _go_all(executor) == 1  # traceback 이 아니라 SystemExit(1)
        assert calls == [2]
        assert "  ERROR: steps 가 리스트가 아니다.\n  phases/ABC-1234/index.json 을 고친 뒤 다시 실행하라.\n" \
            in capsys.readouterr().out
        assert repo("log", "--format=%s").splitlines() == commits_before
        assert builds == []

    def test_non_int_made_by_session(self, executor, repo, capsys):
        commits_before = repo("log", "--format=%s").splitlines()
        builds = self._count_builds(executor)
        assert self._go(executor, lambda s: s.update(step="3")) == 1
        out = capsys.readouterr().out
        self._stopped_untouched(executor, repo, commits_before, builds, 3, out,
                                '  ERROR: steps[3] 의 step 이 정수가 아니다: "3"')

    # --- 세션 직후 step 번호 목록 비교: 겹치지 않게 맞바꾸거나 지우거나 덧붙여도 쓰기·빌드·커밋 전에 멈춘다 ---

    @staticmethod
    def _session_edits(executor, edit, calls):
        """세션 흉내: step 2 세션은 steps 를 edit(steps, own, attempt) 로 고친다(own = 자기 항목 자리). 다른 step 세션은
        자기 항목만 completed 로 적는다. 시도마다 소스 파일 하나를 쓴다."""
        def fake_invoke(step, preamble, attempt):
            calls.append(step["step"])
            _write(Path(executor._root), f"src/S{len(calls)}.java", "class S {}\n")
            idx = json.loads(executor._index_file.read_text())
            own = next((i for i, s in enumerate(idx["steps"]) if s["step"] == step["step"]), None)
            if own is None:
                pass  # 앞 시도에서 자기 항목을 지웠거나 번호를 바꿨다 — 더 고치지 않는다
            elif step["step"] == 2:
                edit(idx["steps"], own, attempt)
            else:
                idx["steps"][own].update(status="completed", summary="요약")
            executor._index_file.write_text(json.dumps(idx, ensure_ascii=False))
            return {}
        executor._invoke_claude = fake_invoke

    @staticmethod
    def _list_line(before, after):
        return f"  ERROR: 세션이 step 번호 목록을 바꿨다 — 세션 전 {before}, 세션 뒤 {after}."

    def _run_edit(self, executor, repo, capsys, edit):
        commits_before = repo("log", "--format=%s").splitlines()
        calls = []
        self._session_edits(executor, edit, calls)
        builds = self._count_builds(executor)
        code = _go_all(executor)
        return code, calls, commits_before, builds, capsys.readouterr().out

    @staticmethod
    def _swap(steps, own, attempt):
        # 자기 항목(2)은 3·pending, 다른 pending 항목(3)은 2·completed — 번호는 겹치지 않는다.
        steps[own].update(step=3)
        steps[3].update(step=2, status="completed", summary="요약")

    def test_swap_numbers(self, executor, repo, top_index, capsys):
        top_before = top_index.read_text()
        code, calls, commits_before, builds, out = self._run_edit(executor, repo, capsys, self._swap)
        assert code == 1
        assert calls == [2]
        assert top_index.read_text() == top_before
        assert all("completed_at" not in s for s in json.loads(executor._index_file.read_text())["steps"][2:])
        self._stopped_untouched(executor, repo, commits_before, builds, 2, out,
                                self._list_line("[0, 1, 2, 3]", "[0, 1, 3, 2]"))

    def test_own_renumbered_to_99(self, executor, repo, capsys):
        def edit(steps, own, attempt):
            steps[own]["step"] = 99
        code, calls, commits_before, builds, out = self._run_edit(executor, repo, capsys, edit)
        assert code == 1
        assert calls == [2]
        assert not any("실패 기록" in c for c in repo("log", "--format=%s").splitlines())
        self._stopped_untouched(executor, repo, commits_before, builds, 2, out,
                                self._list_line("[0, 1, 2, 3]", "[0, 1, 99, 3]"))

    def test_own_deleted(self, executor, repo, capsys):
        def edit(steps, own, attempt):
            del steps[own]
        code, calls, commits_before, builds, out = self._run_edit(executor, repo, capsys, edit)
        assert code == 1
        assert calls == [2]
        assert not any("실패 기록" in c for c in repo("log", "--format=%s").splitlines())
        self._stopped_untouched(executor, repo, commits_before, builds, 2, out,
                                self._list_line("[0, 1, 2, 3]", "[0, 1, 3]"))

    def test_other_pending_deleted(self, executor, repo, top_index, capsys):
        top_before = top_index.read_text()

        def edit(steps, own, attempt):
            steps[own].update(status="completed", summary="요약")
            del steps[3]
        code, calls, commits_before, builds, out = self._run_edit(executor, repo, capsys, edit)
        assert code == 1
        assert calls == [2]
        assert "[ABC-1234] phase 완료" not in repo("log", "--format=%s").splitlines()
        assert "All steps completed!" not in out
        assert top_index.read_text() == top_before
        assert "completed_at" not in json.loads(executor._index_file.read_text())["steps"][2]
        assert _line_in(out, self._list_line("[0, 1, 2, 3]", "[0, 1, 2]"))
        assert repo("log", "--format=%s").splitlines() == commits_before
        assert builds == []

    def test_item_appended(self, executor, repo, capsys):
        def edit(steps, own, attempt):
            steps[own].update(status="completed", summary="요약")
            steps.append({"step": 4, "name": "extra", "status": "pending"})
        code, calls, commits_before, builds, out = self._run_edit(executor, repo, capsys, edit)
        assert code == 1
        assert calls == [2]
        assert "completed_at" not in json.loads(executor._index_file.read_text())["steps"][2]
        self._stopped_untouched(executor, repo, commits_before, builds, 3, out,
                                self._list_line("[0, 1, 2, 3]", "[0, 1, 2, 3, 4]"))

    def test_swap_on_retry(self, executor, repo, capsys):
        real = executor._run_build
        fails = []

        def fail_first():
            if not fails:
                fails.append(1)
                return "AC 빌드 실패(exit 1)"
            return real()

        def edit(steps, own, attempt):
            if attempt == 1:
                steps[own].update(status="completed", summary="요약")
            else:
                self._swap(steps, own, attempt)
        commits_before = repo("log", "--format=%s").splitlines()
        calls = []
        self._session_edits(executor, edit, calls)
        executor._run_build = fail_first
        builds = self._count_builds(executor)
        code = _go_all(executor)
        out = capsys.readouterr().out
        assert code == 1
        assert calls == [2, 2]
        assert builds == [1]  # 1회차 빌드뿐
        assert repo("log", "--format=%s").splitlines() == commits_before
        assert all("completed_at" not in s for s in json.loads(executor._index_file.read_text())["steps"][2:])
        assert _line_in(out, self._list_line("[0, 1, 2, 3]", "[0, 1, 3, 2]"))


def _line_in(out, line):
    return line + "\n  phases/ABC-1234/index.json 을 고친 뒤 다시 실행하라.\n" in out
