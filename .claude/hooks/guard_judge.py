#!/usr/bin/env python3
"""guard-bash.sh 의 판정기. stdin 으로 Bash 명령 원문을 받아 막을 명령마다 한 줄을 찍는다.

출력(마지막 줄이 OK 일 때만 유효):
  BLOCK<TAB>이유   막을 명령
  OK
해석에 실패하면 OK 없이 rc 3, 시간 상한(3초)을 넘기면 OK 없이 rc 4 로 끝낸다
(단 원문 판정이 해석된 뒤 주석을 지운 판정에서 넘기면 원문 결과를 낸다. main 참고).
guard-bash.sh 는 rc 0 이고 출력이 위 형식과 정확히 맞을 때만 판정을 받는다.

guard-bash.sh 는 명령 문자열 전체에 정규식을 먼저 대고, 그 정규식이 통과시킨 명령만 이 판정기에 넘긴다.
이 판정기는 정규식이 놓치는 꼴을 더 막는 데만 쓴다. 정규식이 막은 명령을 풀어 주지 않는다.
셸처럼 토큰을 나눈다: 따옴표 안의 ; | & 는 자르지 않고, sudo·환경변수 대입·git -C 같은 앞붙이를 벗긴 뒤 본다.
원문 그대로 한 번, 셸 주석(# 부터 줄 끝)을 지우고 한 번 판정해 막을 이유를 합친다.
주석을 지운 판정은 더 막거나, 원문이 해석되지 않을 때만 대신 쓰인다.
사례는 tests/guard-bash.cases.md 에 있다.
"""
import os
import re
import shlex
import signal
import sys

PUNCT = ";&|()\n"
SHELLS = {"sh", "bash", "zsh", "dash", "ksh"}
# 뒤에 오는 명령을 그대로 실행하는 앞붙이. 값을 받는 옵션은 그 값까지 건너뛴다.
WRAPPERS = {
    "sudo": {"-u", "-g", "-C", "-U", "-p", "-r", "-t", "-h", "-D"},
    "env": {"-u", "-C", "-S"},
    "nohup": set(), "time": set(), "exec": set(), "command": set(),
    "builtin": set(), "nice": {"-n"}, "timeout": {"-s", "-k"},
    "xargs": {"-n", "-I", "-P", "-L", "-d", "-s", "-E", "-a"},
}
# git push 의 값을 받는 옵션. 값(+meta 등)을 refspec 으로 읽지 않는다.
PUSH_TAKES = {"-o", "--push-option", "--repo", "--receive-pack", "--exec"}
KEYWORDS = {"then", "do", "else", "elif", "if", "while", "until", "{", "}", "!", "time"}
ASSIGN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=.*", re.S)
HEREDOC = re.compile(r"(?<!<)<<(?!<)(-?)[ \t]*(?:'([^']*)'|\"([^\"]*)\"|(\\?)([^\s;&|()<>'\"]+))")


class ParseError(Exception):
    pass


def strip_comment(line, state):
    """한 줄에서 셸 주석을 지운다. 따옴표 밖이고 이스케이프되지 않은 # 가 단어의 첫 글자면 줄 끝까지가 주석이다.
    state 는 (열린 따옴표 글자 또는 None, 지금 자리가 단어의 첫 글자인지, 멈춤)이다.
    줄 앞 상태를 받아 다음 줄 앞 상태를 돌려준다.
    작은따옴표 밖에서 $( ${ $' $" 백틱 중 하나를 만나면 멈춤이 켜지고, 그 자리부터 입력 끝까지 주석을 지우지 않는다.
    그 안쪽의 짝을 따라가지 않으므로, 지울지 애매하면 지우지 않는 쪽(과차단·해석 실패)으로 틀린다.
    주석 안의 따옴표·\\ 는 보지 않는다. 그래서 주석 끝의 \\ 는 다음 줄을 잇지 않는다."""
    quote, start, stop = state
    if stop:
        return line, state
    i, n = 0, len(line)
    while i < n:
        c = line[i]
        if quote == "'":
            if c == "'":
                quote = None
        elif c == "`" or (c == "$" and line[i + 1:i + 2] in ("(", "{", "'", '"')):
            return line, (quote, False, True)
        elif quote == '"':
            if c == "\\":
                i += 1
            elif c == '"':
                quote = None
        elif c == "#" and start:
            return line[:i], (None, True, False)
        elif c == "\\":
            if i + 1 == n:  # 줄 이음: 다음 줄 첫 글자는 \ 앞 자리의 단어 상태를 잇는다
                return line, (None, start, False)
            i += 1
            start = False
        elif c in "'\"":
            quote, start = c, False
        else:
            start = c in " \t;&|()"
        i += 1
    return line, (quote, quote is None, False)


def strip_heredocs(text, strip):
    """heredoc 본문을 지운다. 본문은 명령이 아니라 데이터다.
    단 셸(sh·bash 등)에 먹이는 heredoc 은 본문이 곧 명령이라 남긴다.
    strip 이 참이면 셸 주석도 지운다. 셸에 먹이는 본문은 구분자를 인용했을 때만 주석을 지운다.
    인용하지 않은 구분자의 본문은 바깥 셸이 먼저 전개하므로 주석 줄의 $(…) 도 실행된다.
    주석은 본문이 아닌 줄에서 heredoc 표시를 찾기 전에 지운다. 주석 안의 << 는 heredoc 이 아니다."""
    out, lines, i = [], text.split("\n"), 0
    state = (None, True, False)
    while i < len(lines):
        line = lines[i]
        if strip:
            line, state = strip_comment(line, state)
        out.append(line)
        i += 1
        marks = HEREDOC.findall(line)
        if not marks:
            continue
        first = line.strip().split(None, 1)[0] if line.strip() else ""
        feeds_shell = os.path.basename(first) in SHELLS
        for dash, q1, q2, esc, bare in marks:
            word = q1 or q2 or bare
            quoted = bool(q1 or q2 or esc)  # 빈 구분자 '' 처럼 애매하면 인용하지 않은 것으로 본다
            while i < len(lines):
                body = lines[i]
                i += 1
                end = (body.lstrip("\t") if dash else body) == word
                if feeds_shell:
                    if strip:
                        stripped, state = strip_comment(body, state)
                        body = stripped if quoted else body
                    out.append(body)
                if end:
                    break
    return "\n".join(out)


def subcommands(cmd, strip):
    text = strip_heredocs(cmd, strip).replace("\\\n", " ")
    lex = shlex.shlex(text, posix=True, punctuation_chars=PUNCT)
    lex.whitespace = " \t\r"
    lex.commenters = ""
    lex.whitespace_split = True
    cur = []
    try:
        for tok in lex:
            if tok and set(tok) <= set(PUNCT):
                if cur:
                    yield cur
                cur = []
            else:
                cur.append(tok)
    except ValueError as e:  # 닫히지 않은 따옴표 등
        raise ParseError(str(e))
    if cur:
        yield cur


def strip_prefix(argv):
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in KEYWORDS or ASSIGN.fullmatch(a):
            i += 1
            continue
        name = os.path.basename(a)
        if name in WRAPPERS:
            if name == "command" and i + 1 < len(argv) and argv[i + 1] in ("-v", "-V"):
                return []  # command -v 는 찾기만 하고 실행하지 않는다
            takes = WRAPPERS[name]
            i += 1
            while i < len(argv) and (argv[i].startswith("-") or ASSIGN.fullmatch(argv[i])
                                     or (name == "timeout" and re.fullmatch(r"[0-9.]+[smhd]?", argv[i]))):
                i += 2 if argv[i] in takes else 1
            continue
        break
    return argv[i:]


def judge(argv, out, depth, strip):
    argv = strip_prefix(argv)
    if not argv:
        return
    prog, args = os.path.basename(argv[0]), argv[1:]

    if prog in SHELLS:
        if any(a.startswith("-") and not a.startswith("--") and "n" in a[1:] for a in args):
            return  # -n 은 구문 검사만 한다
        for j, a in enumerate(args):
            if a.startswith("-") and not a.startswith("--") and "c" in a[1:]:
                if j + 1 < len(args) and depth < 3:
                    judge_text(args[j + 1], out, depth + 1, strip)
                return
            if not a.startswith("-"):
                return
        return
    if prog == "eval" and depth < 3:
        judge_text(" ".join(args), out, depth + 1, strip)
        return
    if prog == "rm":
        args = args[:args.index("--")] if "--" in args else args  # -- 뒤는 파일 이름이다
        short = "".join(a[1:] for a in args if a.startswith("-") and not a.startswith("--"))
        rec = "r" in short or "R" in short or "--recursive" in args
        force = "f" in short or "--force" in args
        if rec and force:
            out.append("BLOCK\trm 재귀 강제 삭제")
        return
    if prog == "git":
        k = 0
        while k < len(args) and args[k].startswith("-"):
            k += 2 if args[k] in ("-C", "-c") else 1
        sub, rest = args[k:k + 1], args[k + 1:]
        rest = rest[:rest.index("--")] if "--" in rest else rest  # -- 뒤는 경로다
        if sub == ["push"] and ("--dry-run" in rest or any(
                a.startswith("-") and not a.startswith("--") and "n" in a[1:].split("o", 1)[0] for a in rest)):
            return  # dry-run 은 원격을 바꾸지 않는다
        if sub == ["push"]:
            skip = False
            for a in rest:
                if skip:  # 값을 받는 옵션의 값(--push-option +x 등)
                    skip = False
                    continue
                if a in PUSH_TAKES:
                    skip = True
                    continue
                if a.startswith("--force") or (a.startswith("-") and not a.startswith("--") and "f" in a[1:].split("o", 1)[0]) \
                        or (a.startswith("+") and len(a) > 1):
                    out.append("BLOCK\tgit 강제 push(--force-with-lease 포함)")
                    return
        if sub == ["reset"] and "--hard" in rest:
            out.append("BLOCK\tgit reset --hard")
        return


def judge_text(text, out, depth, strip):
    for argv in subcommands(text, strip):
        judge(argv, out, depth, strip)


def judge_all(cmd, strip):
    """막을 이유 목록. 해석에 실패하면 None."""
    out = []
    try:
        judge_text(cmd, out, 0, strip)
    except ParseError:
        return None
    return out


class Timeout(Exception):
    pass


def on_alarm(*_):
    raise Timeout


def main():
    # 시간 상한 3초(두 판정을 합쳐서). 원문 판정까지에서 넘으면 OK 없이 rc 4 로 끝난다.
    signal.signal(signal.SIGALRM, on_alarm)
    signal.alarm(3)
    try:
        # 입출력은 바이트로 다루고 UTF-8 로 고정한다(로캘·PYTHONIOENCODING 에 기대지 않는다).
        # UTF-8 이 아닌 바이트는 대체 문자(U+FFFD)로 바꿔 읽는다.
        cmd = sys.stdin.buffer.read().decode("utf-8", errors="replace")
        raw = judge_all(cmd, False)
    except Timeout:
        return 4
    # 원문 판정과 주석을 지운 판정의 막을 이유를 합친다. 합치기는 이유를 더하기만 한다.
    # 원문이 막으면 주석을 지운 판정은 하지 않는다. 원문이 해석에 실패하면 주석을 지운 쪽 결과만 남고,
    # 둘 다 실패하면 해석 실패다. 주석을 지운 판정 중 시간이 넘으면 원문이 해석됐을 때만 원문 결과를 쓴다.
    out = raw
    if not raw:
        try:
            cooked = judge_all(cmd, True)
        except Timeout:
            if raw is None:
                return 4
            cooked = []
        if raw is None and cooked is None:
            return 3
        out = (raw or []) + (cooked or [])
    lines = list(dict.fromkeys(out)) + ["OK"]
    sys.stdout.buffer.write(("\n".join(lines) + "\n").encode("utf-8"))
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
