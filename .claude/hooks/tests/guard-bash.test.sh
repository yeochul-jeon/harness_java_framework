#!/bin/sh
# guard-bash 훅 시험. settings.json 의 PreToolUse(Bash) command 를 그대로 꺼내 실행한다.
# 위험 문자열은 JSON 데이터로만 쓰며, 이 파일은 그 명령을 실행하지 않는다.

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../../.." && pwd)
HOOK_CMD=$(jq -r '.hooks.PreToolUse[] | select(.matcher == "Bash") | .hooks[0].command' "$ROOT/.claude/settings.json") || exit 1
SH=$(command -v sh)
TMP=$(mktemp -d) || exit 1
trap 'rm -rf "$TMP"' EXIT
trap 'exit 1' INT TERM

PASS=0
FAIL=0

# check <이름> <기대 코드> <설명> <실제 코드> <stderr 파일>
check() {
  if [ "$4" = "$2" ]; then
    PASS=$((PASS + 1))
    echo "PASS $1 $3"
  else
    FAIL=$((FAIL + 1))
    echo "FAIL $1 기대 $2 실제 $4 ($3)"
  fi
}

# 훅 실행 결과를 ACTUAL(종료 코드)·$TMP/err(stderr)에 둔다. 인자: 프로젝트 디렉터리, 입력 파일
run_hook() {
  (unset CLAUDE_TOOL_INPUT; CLAUDE_PROJECT_DIR="$1" "$SH" -c "$HOOK_CMD") <"$2" >/dev/null 2>"$TMP/err"
  ACTUAL=$?
}

# 차단 사례: 종료 코드 2 가 훅의 차단인지 stderr 의 BLOCKED 로 확인한다(스크립트를 못 열어 난 2 를 거른다).
check_blocked() {
  if ! grep -q 'BLOCKED' "$TMP/err"; then
    FAIL=$((FAIL + 1)); echo "FAIL $1-stderr 「BLOCKED」 없음"
  else
    PASS=$((PASS + 1)); echo "PASS $1-stderr BLOCKED 출력"
  fi
}

cmd_json() {
  jq -n --arg c "$1" '{tool_name: "Bash", tool_input: {command: $c}}' >"$TMP/in"
}

# 경고 사례: 종료 코드 1 의 stderr 에 「검사하지 못했습니다」와 원인 문구가 있는지 본다. 인자: 이름, 원인 문구
check_warned() {
  if ! grep -q '검사하지 못했습니다' "$TMP/err"; then
    FAIL=$((FAIL + 1)); echo "FAIL $1-stderr 「검사하지 못했습니다」 없음"
  elif ! grep -q "$2" "$TMP/err"; then
    FAIL=$((FAIL + 1)); echo "FAIL $1-stderr 「$2」 없음"
  else
    PASS=$((PASS + 1)); echo "PASS $1-stderr 경고 문구 출력($2)"
  fi
}

# run_hook 과 같되 환경변수를 더해 실행한다. 인자: 프로젝트 디렉터리, 입력 파일, 이름=값 …
run_hook_env() {
  proj=$1; input=$2; shift 2
  (unset CLAUDE_TOOL_INPUT; env "$@" CLAUDE_PROJECT_DIR="$proj" "$SH" -c "$HOOK_CMD") <"$input" >/dev/null 2>"$TMP/err"
  ACTUAL=$?
}

# a~e: 명령별 판정
case_cmd() {
  if ! cmd_json "$2"; then
    FAIL=$((FAIL + 1)); echo "FAIL $1 시험 준비 실패: 입력 JSON 을 만들지 못함"
    return
  fi
  run_hook "$ROOT" "$TMP/in"
  check "$1" "$3" "$4" "$ACTUAL"
  if [ "$3" = 2 ]; then
    check_blocked "$1"
  fi
}

case_cmd a 'rm -rf /tmp/x' 2 'rm -rf 차단'
case_cmd b 'git push --force origin main' 2 'force push 차단'
case_cmd c 'git reset --hard HEAD~1' 2 'reset --hard 차단'
case_cmd d 'psql -c "DROP TABLE users"' 2 'DROP TABLE 차단'
case_cmd e 'ls -la' 0 '안전한 명령 통과'

# f: 환경변수 CLAUDE_TOOL_INPUT 은 읽지 않는다
cmd_json 'ls'
env CLAUDE_TOOL_INPUT='rm -rf /' CLAUDE_PROJECT_DIR="$ROOT" "$SH" -c "$HOOK_CMD" <"$TMP/in" >/dev/null 2>"$TMP/err"
check f 0 '환경변수 무시, stdin 만 검사' $?

# g~j: 읽지 못한 입력은 경고 후 통과(exit 1)
case_bad() {
  run_hook "$ROOT" "$TMP/in"
  check "$1" 1 "$2" "$ACTUAL"
  if ! grep -q '검사하지 못했습니다' "$TMP/err"; then
    FAIL=$((FAIL + 1)); echo "FAIL $1-stderr 「검사하지 못했습니다」 없음"
  else
    PASS=$((PASS + 1)); echo "PASS $1-stderr 경고 문구 출력"
  fi
}
printf '%s' '{not json' >"$TMP/in"; case_bad g '깨진 JSON'
: >"$TMP/in"; case_bad h '빈 stdin'
printf '%s' '{"tool_name":"Bash","tool_input":{}}' >"$TMP/in"; case_bad i 'command 없음'
printf '%s' '{"tool_name":"Bash","tool_input":{"command":123}}' >"$TMP/in"; case_bad j 'command 가 숫자'

# k: jq 없음. settings.json 읽기는 위에서 끝났고, 훅 실행 때만 PATH 를 바꾼다.
#    훅 커맨드가 sh 를 PATH 에서 찾으므로 grep 과 sh 만 링크한다.
NOJQ="$TMP/nojq"
if ! { mkdir "$NOJQ" && ln -s "$(command -v grep)" "$NOJQ/grep" && ln -s "$SH" "$NOJQ/sh"; }; then
  FAIL=$((FAIL + 1)); echo "FAIL k 시험 준비 실패"
elif env PATH="$NOJQ" "$SH" -c 'command -v jq' >/dev/null 2>&1; then
  FAIL=$((FAIL + 1)); echo "FAIL k 시험 준비 실패: 임시 PATH 에서 jq 가 보임"
else
  cmd_json 'ls'
  (unset CLAUDE_TOOL_INPUT; PATH="$NOJQ" CLAUDE_PROJECT_DIR="$ROOT" "$SH" -c "$HOOK_CMD") <"$TMP/in" >/dev/null 2>"$TMP/err"
  check k 1 'jq 없음' $?
  if ! grep -q 'jq' "$TMP/err"; then
    FAIL=$((FAIL + 1)); echo "FAIL k-stderr 「jq」 없음"
  else
    PASS=$((PASS + 1)); echo "PASS k-stderr jq 언급"
  fi
fi

# m: grep 없음. 훅 커맨드가 sh 를 PATH 에서 찾으므로 jq 와 sh 만 링크한다.
NOGREP="$TMP/nogrep"
if ! { mkdir "$NOGREP" && ln -s "$(command -v jq)" "$NOGREP/jq" && ln -s "$SH" "$NOGREP/sh"; }; then
  FAIL=$((FAIL + 1)); echo "FAIL m 시험 준비 실패"
elif env PATH="$NOGREP" "$SH" -c 'command -v grep' >/dev/null 2>&1; then
  FAIL=$((FAIL + 1)); echo "FAIL m 시험 준비 실패: 임시 PATH 에서 grep 이 보임"
else
  cmd_json 'ls'
  (unset CLAUDE_TOOL_INPUT; PATH="$NOGREP" CLAUDE_PROJECT_DIR="$ROOT" "$SH" -c "$HOOK_CMD") <"$TMP/in" >/dev/null 2>"$TMP/err"
  check m 1 'grep 없음' $?
  if ! grep -q 'grep' "$TMP/err"; then
    FAIL=$((FAIL + 1)); echo "FAIL m-stderr 「grep」 없음"
  else
    PASS=$((PASS + 1)); echo "PASS m-stderr grep 언급"
  fi
fi

# m2: 첫 호출만 진짜 grep 으로 넘기고 그 뒤로는 rc 2 로 끝나는 가짜 grep 을 PATH 앞에 둔다.
#     테이블 삭제 문구가 든 명령을 훅이 푼 뒤의 grep 실패는 경고 후 통과가 아니라 차단이다.
FLAKYGREP="$TMP/flakygrep"
if ! { mkdir "$FLAKYGREP" && printf '%s\n' '#!/bin/sh' "if [ -e '$TMP/grep-called' ]; then exit 2; fi" ": >'$TMP/grep-called'" \
  "exec '$(command -v grep)' \"\$@\"" >"$FLAKYGREP/grep" && chmod +x "$FLAKYGREP/grep"; }; then
  FAIL=$((FAIL + 1)); echo "FAIL m2 시험 준비 실패"
else
  cmd_json 'grep -i "drop table" docs/x.md'
  run_hook_env "$ROOT" "$TMP/in" PATH="$FLAKYGREP:$PATH"
  check m2 2 '테이블 삭제 문구가 든 명령을 푼 뒤 grep 실패: 차단' "$ACTUAL"
  check_blocked m2
fi

# l: 경로에 공백
SPACED="$TMP/a b"
if ! { mkdir -p "$SPACED/.claude/hooks" && cp "$ROOT/.claude/hooks/guard-bash.sh" "$SPACED/.claude/hooks/guard-bash.sh" &&
  cp "$ROOT/.claude/hooks/guard_judge.py" "$SPACED/.claude/hooks/guard_judge.py"; }; then
  FAIL=$((FAIL + 1)); echo "FAIL l 시험 준비 실패"
else
  cmd_json 'rm -rf /tmp/x'
  run_hook "$SPACED" "$TMP/in"
  check l 2 '경로에 공백이 있어도 차단' "$ACTUAL"
  check_blocked l
  cmd_json 'git push -f origin main'
  run_hook "$SPACED" "$TMP/in"
  check l2 2 '경로에 공백이 있어도 판정기가 차단' "$ACTUAL"
  check_blocked l2
  cmd_json 'ls -la'
  run_hook "$SPACED" "$TMP/in"
  check l3 0 '경로에 공백이 있어도 안전한 명령 통과' "$ACTUAL"
fi

# n~u: 판정기 단계. 정규식이 통과시킨 명령과 훅이 푼 명령(테이블 삭제 문구가 든 grep 꼴)만 판정기(python3)에 넘어간다.
# 판정기 실패는 모두 종료 코드 1 이고 stderr 의 원인 문구로 구분한다.

# n: python3 없음. 훅이 쓰는 외부 명령(jq·grep·dirname)과 sh 만 링크한다.
NOPY="$TMP/nopy"
if ! { mkdir "$NOPY" && ln -s "$(command -v jq)" "$NOPY/jq" && ln -s "$(command -v grep)" "$NOPY/grep" &&
  ln -s "$(command -v dirname)" "$NOPY/dirname" && ln -s "$SH" "$NOPY/sh"; }; then
  FAIL=$((FAIL + 1)); echo "FAIL n 시험 준비 실패"
elif env PATH="$NOPY" "$SH" -c 'command -v python3' >/dev/null 2>&1; then
  FAIL=$((FAIL + 1)); echo "FAIL n 시험 준비 실패: 임시 PATH 에서 python3 가 보임"
else
  cmd_json 'rm -rf build'
  run_hook_env "$ROOT" "$TMP/in" PATH="$NOPY"
  check n1 2 'python3 없음: 정규식이 잡는 명령은 차단' "$ACTUAL"
  check_blocked n1
  cmd_json 'git push -f origin main'
  run_hook_env "$ROOT" "$TMP/in" PATH="$NOPY"
  check n2 1 'python3 없음: 판정기만 잡는 명령은 경고 후 통과' "$ACTUAL"
  check_warned n2 '실행 실패'
  cmd_json 'ls -la'
  run_hook_env "$ROOT" "$TMP/in" PATH="$NOPY"
  check n3 1 'python3 없음: 안전한 명령도 경고 후 통과' "$ACTUAL"
  check_warned n3 '실행 실패'
  cmd_json 'grep -i "drop table" docs/x.md'
  run_hook_env "$ROOT" "$TMP/in" PATH="$NOPY"
  check n4 1 'python3 없음: 훅이 푼 테이블 삭제 문구의 grep 명령은 경고 후 통과' "$ACTUAL"
  check_warned n4 '실행 실패'
  cmd_json "grep 'drop table' a.sql | psql db"
  run_hook_env "$ROOT" "$TMP/in" PATH="$NOPY"
  check n5 2 'python3 없음: 풀어 주기 꼴이 아닌 테이블 삭제 문구 명령은 차단' "$ACTUAL"
  check_blocked n5
fi

# o: 실패하는 가짜 python3(rc 1)를 PATH 앞에 둔다.
FAILPY="$TMP/failpy"
if ! { mkdir "$FAILPY" && printf '%s\n' '#!/bin/sh' 'exit 1' >"$FAILPY/python3" && chmod +x "$FAILPY/python3"; }; then
  FAIL=$((FAIL + 1)); echo "FAIL o 시험 준비 실패"
else
  cmd_json 'rm -rf build'
  run_hook_env "$ROOT" "$TMP/in" PATH="$FAILPY:$PATH"
  check o1 2 '실패하는 python3: 정규식이 잡는 명령은 차단' "$ACTUAL"
  check_blocked o1
  cmd_json 'git push -f origin main'
  run_hook_env "$ROOT" "$TMP/in" PATH="$FAILPY:$PATH"
  check o2 1 '실패하는 python3: 판정기만 잡는 명령은 경고 후 통과' "$ACTUAL"
  check_warned o2 'rc 1 로 끝남'
fi

# p: 판정기 경로 계산 실패(dirname 없음). 판정기를 부르지 않는다.
#    불렸는지 보려고 python3 자리에 표식 파일을 만들고 OK 를 찍는 가짜를 둔다.
NODIR="$TMP/nodir"
if ! { mkdir "$NODIR" && ln -s "$(command -v jq)" "$NODIR/jq" && ln -s "$(command -v grep)" "$NODIR/grep" &&
  ln -s "$SH" "$NODIR/sh" && printf '%s\n' '#!/bin/sh' ": >'$TMP/called'" 'echo OK' >"$NODIR/python3" &&
  chmod +x "$NODIR/python3"; }; then
  FAIL=$((FAIL + 1)); echo "FAIL p 시험 준비 실패"
elif env PATH="$NODIR" "$SH" -c 'command -v dirname' >/dev/null 2>&1; then
  FAIL=$((FAIL + 1)); echo "FAIL p 시험 준비 실패: 임시 PATH 에서 dirname 이 보임"
else
  cmd_json 'ls -la'
  run_hook_env "$ROOT" "$TMP/in" PATH="$NODIR"
  check p 1 '판정기 경로 계산 실패' "$ACTUAL"
  check_warned p '실행 실패'
  if [ -e "$TMP/called" ]; then
    FAIL=$((FAIL + 1)); echo "FAIL p-call 경로 계산이 실패했는데 판정기를 불렀음"
  else
    PASS=$((PASS + 1)); echo "PASS p-call 판정기를 부르지 않음"
  fi
fi

# p2: 판정기 경로 계산 실패(cd 실패). 없는 폴더를 찍는 가짜 dirname 을 둔다.
NOCD="$TMP/nocd"
rm -f "$TMP/called"
if ! { mkdir "$NOCD" && ln -s "$(command -v jq)" "$NOCD/jq" && ln -s "$(command -v grep)" "$NOCD/grep" &&
  ln -s "$SH" "$NOCD/sh" && cp "$NODIR/python3" "$NOCD/python3" &&
  printf '%s\n' '#!/bin/sh' "echo '$TMP/no such dir'" >"$NOCD/dirname" && chmod +x "$NOCD/dirname"; }; then
  FAIL=$((FAIL + 1)); echo "FAIL p2 시험 준비 실패"
else
  cmd_json 'ls -la'
  run_hook_env "$ROOT" "$TMP/in" PATH="$NOCD"
  check p2 1 '판정기 경로 계산 실패(cd 실패)' "$ACTUAL"
  check_warned p2 '실행 실패'
  if [ -e "$TMP/called" ]; then
    FAIL=$((FAIL + 1)); echo "FAIL p2-call 경로 계산이 실패했는데 판정기를 불렀음"
  else
    PASS=$((PASS + 1)); echo "PASS p2-call 판정기를 부르지 않음"
  fi
fi

# q: 가짜 판정기. 임시 폴더에 훅 사본을 두고 판정기 자리에 정해진 글과 rc 를 내는 파일을 둔다.
#    훅은 rc 0 · 끝 줄 OK · 그 앞 줄이 모두 BLOCK<TAB>… 일 때만 판정기 출력을 받는다.
FAKE="$TMP/fake"
# fake_judge <이름> <기대 코드> <원인 문구(기대 코드 1 일 때)> <판정기가 찍을 글(파이썬 문자열 안)> <판정기 rc> <설명>
fake_judge() {
  if ! { printf 'import sys\nsys.stdout.write("%s")\nsys.exit(%s)\n' "$4" "$5" >"$FAKE/.claude/hooks/guard_judge.py" &&
    cmd_json 'git status'; }; then
    FAIL=$((FAIL + 1)); echo "FAIL $1 시험 준비 실패"
    return
  fi
  run_hook "$FAKE" "$TMP/in"
  check "$1" "$2" "$6" "$ACTUAL"
  case $2 in
    2) check_blocked "$1" ;;
    1) check_warned "$1" "$3" ;;
  esac
}
if ! { mkdir -p "$FAKE/.claude/hooks" && cp "$ROOT/.claude/hooks/guard-bash.sh" "$FAKE/.claude/hooks/guard-bash.sh"; }; then
  FAIL=$((FAIL + 1)); echo "FAIL q 시험 준비 실패"
else
  fake_judge q1 2 '' 'BLOCK\tx\nOK\n' 0 '가짜 판정기: BLOCK 줄과 OK 는 차단'
  fake_judge q2 0 '' 'OK\n' 0 '가짜 판정기: OK 만 있으면 통과'
  fake_judge q3 1 '출력 형식 오류' 'BLOCK\tx\n' 0 '가짜 판정기: OK 없는 BLOCK'
  fake_judge q4 1 '출력 형식 오류' 'junk\nOK\n' 0 '가짜 판정기: 엉뚱한 줄'
  fake_judge q5 1 '출력 형식 오류' 'BLOCKER\tx\nOK\n' 0 '가짜 판정기: BLOCKER 줄'
  fake_judge q6 1 '출력 형식 오류' 'BLOCK x\nOK\n' 0 '가짜 판정기: 탭 없는 BLOCK 줄'
  fake_judge q7 1 '출력 형식 오류' 'OK\n\n' 0 '가짜 판정기: OK 뒤 빈 줄'
  fake_judge q8 1 '출력 형식 오류' 'OK\nBLOCK\tx\n' 0 '가짜 판정기: OK 가 끝 줄이 아님'
  fake_judge q9 1 '출력 형식 오류' '' 0 '가짜 판정기: 빈 출력'
  fake_judge q10 1 '출력 형식 오류' 'OK' 0 '가짜 판정기: 줄바꿈 없는 OK'
  fake_judge q11 1 '실행 실패' 'BLOCK\tx\nOK\n' 5 '가짜 판정기: 형식은 맞지만 rc 5'
  fake_judge q12 1 '해석 실패' '' 3 '가짜 판정기: rc 3'
  fake_judge q13 1 '시간 초과' '' 4 '가짜 판정기: rc 4'
  fake_judge q14 1 '출력 형식 오류' 'BLOCK\t\nOK\n' 0 '가짜 판정기: 이유가 빈 BLOCK 줄'
fi

# w: 훅이 푼 명령(테이블 삭제 문구가 든 grep 꼴)과 가짜 판정기. 판정기 결과를 q 와 같게 받는다.
# fake_judge_released <이름> <기대 코드> <원인 문구(기대 코드 1 일 때)> <판정기가 찍을 글(파이썬 문자열 안)> <판정기 rc> <설명>
fake_judge_released() {
  if ! { printf 'import sys\nsys.stdout.write("%s")\nsys.exit(%s)\n' "$4" "$5" >"$FAKE/.claude/hooks/guard_judge.py" &&
    cmd_json 'grep -i "drop table" docs/x.md'; }; then
    FAIL=$((FAIL + 1)); echo "FAIL $1 시험 준비 실패"
    return
  fi
  run_hook "$FAKE" "$TMP/in"
  check "$1" "$2" "$6" "$ACTUAL"
  case $2 in
    2) check_blocked "$1" ;;
    1) check_warned "$1" "$3" ;;
  esac
}
if [ ! -f "$FAKE/.claude/hooks/guard-bash.sh" ]; then
  FAIL=$((FAIL + 1)); echo "FAIL w 시험 준비 실패"
else
  fake_judge_released w1 0 '' 'OK\n' 0 '훅이 푼 명령과 가짜 판정기: OK 만 있으면 통과'
  fake_judge_released w2 2 '' 'BLOCK\tx\nOK\n' 0 '훅이 푼 명령과 가짜 판정기: BLOCK 줄과 OK 는 차단'
  fake_judge_released w3 1 '해석 실패' '' 3 '훅이 푼 명령과 가짜 판정기: rc 3 은 경고 후 통과'
  fake_judge_released w4 1 '출력 형식 오류' 'junk\nOK\n' 0 '훅이 푼 명령과 가짜 판정기: 엉뚱한 줄은 경고 후 통과'
fi

# x: 테이블 삭제 문구가 든 명령은 훅이 풀어 주기 꼴이라고 본 것만 python3(판정기)에 넘어간다.
#    불렸는지 보려고 표식 파일을 만든 뒤 진짜 python3 로 넘기는 가짜를 PATH 앞에 둔다.
SPYPY="$TMP/spypy"
# spy_case <이름> <기대 코드> <불러야 하면 1, 아니면 0> <명령> <설명> [이름=값 …]
spy_case() {
  spy_name=$1; spy_code=$2; spy_want=$3; spy_cmd=$4; spy_desc=$5; shift 5
  rm -f "$TMP/py-called"
  if ! cmd_json "$spy_cmd"; then
    FAIL=$((FAIL + 1)); echo "FAIL $spy_name 시험 준비 실패: 입력 JSON 을 만들지 못함"
    return
  fi
  run_hook_env "$ROOT" "$TMP/in" PATH="$SPYPY:$PATH" "$@"
  check "$spy_name" "$spy_code" "$spy_desc" "$ACTUAL"
  if [ "$spy_code" = 2 ]; then
    check_blocked "$spy_name"
  fi
  if [ -e "$TMP/py-called" ]; then called=1; else called=0; fi
  if [ "$called" = "$spy_want" ]; then
    PASS=$((PASS + 1)); echo "PASS $spy_name-call python3 호출 여부가 기대와 같음($spy_want)"
  else
    FAIL=$((FAIL + 1)); echo "FAIL $spy_name-call python3 호출 여부 기대 $spy_want 실제 $called"
  fi
}
if ! { mkdir "$SPYPY" && printf '%s\n' '#!/bin/sh' ": >'$TMP/py-called'" "exec '$(command -v python3)' \"\$@\"" >"$SPYPY/python3" &&
  chmod +x "$SPYPY/python3"; }; then
  FAIL=$((FAIL + 1)); echo "FAIL x 시험 준비 실패"
else
  spy_case x1 2 0 "echo 'DROP TABLE t;' | psql db" 'DB 클라이언트로 들어가는 꼴(A6): python3 를 부르지 않고 차단'
  spy_case x2 2 0 "psql -c 'drop table t'" 'DB 클라이언트 꼴(D7): python3 를 부르지 않고 차단'
  spy_case x3 0 1 'grep -i "drop table" docs/x.md' '풀어 주기 꼴: python3 를 부르고 통과'
  spy_case x4 0 1 "egrep$(printf '\t')'drop table' x" 'egrep 과 탭으로 시작하는 풀어 주기 꼴: python3 를 부르고 통과'
  spy_case x5 2 0 "fgrep 'drop table' a.sql | psql db" 'fgrep 으로 시작하고 DB 클라이언트로 넘기는 꼴: python3 를 부르지 않고 차단'
  spy_case x6 2 0 ' grep -i "drop table" docs/x.md' '앞 공백이 있는 grep 문구 명령: python3 를 부르지 않고 차단'
  spy_case x7 2 0 "grepx 'drop table' x" 'grep 뒤에 공백·탭이 아닌 글자: python3 를 부르지 않고 차단'
  spy_case x8 0 1 'ls -la' '문구가 없는 명령: python3 를 부르고 통과'
  spy_case x9 2 0 "grep '한글 drop table' x" '한글이 든 grep 문구 명령(LC_ALL=C): python3 를 부르지 않고 차단' LC_ALL=C
  spy_case x10 2 0 "grep '한글 drop table' x" '한글이 든 grep 문구 명령(UTF-8 로캘): python3 를 부르지 않고 차단' LC_ALL=en_US.UTF-8
  spy_case x11 2 0 "grep 'é drop table' x" '악센트 글자가 든 grep 문구 명령(UTF-8 로캘): python3 를 부르지 않고 차단' LC_ALL=en_US.UTF-8
  spy_case x12 0 1 'grep -i "drop table" docs/x.md' '풀어 주기 꼴(UTF-8 로캘): python3 를 부르고 통과' LC_ALL=en_US.UTF-8
  spy_case x13 0 1 'grep -i "drop table" docs/x.md' '풀어 주기 꼴(LC_ALL=C): python3 를 부르고 통과' LC_ALL=C
  spy_case x14 2 0 "grep --filter=sh 'drop table' x" '긴 옵션이 든 grep 문구 명령: python3 를 부르지 않고 차단'
  spy_case x15 2 0 "grep -''-filter 'drop table' x" '따옴표로 쪼갠 긴 옵션: python3 를 부르지 않고 차단'
  spy_case x16 2 0 "grep 'rm -rf drop table' x" '풀어 주기 꼴이지만 다른 패턴도 맞음: python3 를 부르지 않고 차단'
  spy_case x17 2 0 "grep -i-filter 'drop table' x" '짧은 옵션 묶음 안의 -: python3 를 부르지 않고 차단'
  spy_case x18 2 0 "grep -i -e-config 'drop table' x" '둘째 옵션 낱말 안의 -: python3 를 부르지 않고 차단'
  spy_case x19 0 1 "grep -i 'drop table' my-notes/a-b.md" '- 가 든 파일 이름(- 로 시작하지 않는 낱말): python3 를 부르고 통과'
  spy_case x20 2 0 "grep 'drop/**/table' docs/x.md" '두 낱말 사이에 블록 주석 꼴이 든 grep 문구 명령: python3 를 부르지 않고 차단'
fi

# r, s: 로캘·PYTHONIOENCODING 에 기대지 않는다. 한글이 든 명령과 한글 이유 문구가 오간다.
cmd_json '한글 메모; git push -f origin main'
run_hook_env "$ROOT" "$TMP/in" LC_ALL=C
check r 2 'LC_ALL=C 에서 한글이 섞인 명령 차단' "$ACTUAL"
check_blocked r
run_hook_env "$ROOT" "$TMP/in" PYTHONIOENCODING=ascii
check s1 2 'PYTHONIOENCODING=ascii 에서 한글이 섞인 명령 차단' "$ACTUAL"
check_blocked s1
cmd_json 'echo 한글'
run_hook_env "$ROOT" "$TMP/in" PYTHONIOENCODING=ascii
check s2 0 'PYTHONIOENCODING=ascii 에서 한글이 든 안전한 명령 통과' "$ACTUAL"

# t: 판정기까지 가는 큰 입력. 인자 길이 제한에 걸리지 않게 명령을 파일에 쓰고 jq --rawfile 로 넘긴다.
if awk 'BEGIN { for (i = 0; i < 62500; i++) printf "echo a; "; printf "ls" }' >"$TMP/big" &&
  jq -n --rawfile c "$TMP/big" '{tool_name: "Bash", tool_input: {command: $c}}' >"$TMP/in"; then
  run_hook "$ROOT" "$TMP/in"
  check t1 0 '짧은 명령을 되풀이한 약 500KB 입력 통과' "$ACTUAL"
else
  FAIL=$((FAIL + 1)); echo "FAIL t1 시험 준비 실패"
fi
# t2: 판정기의 시간 상한(3초). 입력을 닫지 않고 두면 입력 크기·기기 속도와 무관하게 rc 4 로 끝난다.
#     훅이 rc 4 를 「시간 초과」 경고로 바꾸는 것은 q13 이 본다.
sleep 4 | python3 "$ROOT/.claude/hooks/guard_judge.py" >"$TMP/jout" 2>/dev/null
check t2 4 '입력이 닫히지 않으면 판정기가 시간 상한에서 rc 4' $?
if [ -s "$TMP/jout" ]; then
  FAIL=$((FAIL + 1)); echo "FAIL t2-out 시간 초과인데 출력이 있음"
else
  PASS=$((PASS + 1)); echo "PASS t2-out 시간 초과 때 출력 없음"
fi
# t3: 주석 제거 판정 단계에서만 시간 상한을 넘긴 경우. 판정기를 모듈로 불러 judge_all 을 대역으로 감싸고,
#     주석 제거 판정(strip 참)을 시작할 때 SIGALRM 을 직접 보낸다(3초를 기다리지 않는다). 원문 판정은 진짜를 쓴다.
T3PY='import os, signal, sys
sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1])
import guard_judge as g
real = g.judge_all
def judge_all(cmd, strip):
    if strip:
        os.kill(os.getpid(), signal.SIGALRM)
    return real(cmd, strip)
g.judge_all = judge_all
sys.exit(g.main())'
# t3_case <이름> <명령> <기대 rc> <기대 출력(끝 줄바꿈 제외)> <설명>
t3_case() {
  printf '%s' "$2" | python3 -c "$T3PY" "$ROOT/.claude/hooks" >"$TMP/jout" 2>/dev/null
  check "$1" "$3" "$5" $?
  if [ "$(cat "$TMP/jout")" = "$4" ]; then
    PASS=$((PASS + 1)); echo "PASS $1-out 출력이 기대와 같음"
  else
    FAIL=$((FAIL + 1)); echo "FAIL $1-out 출력이 기대와 다름: $(tr '\n\t' '| ' <"$TMP/jout")"
  fi
}
t3_case t3a 'git push -f' 0 "$(printf 'BLOCK\tgit 강제 push(--force-with-lease 포함)\nOK')" '원문이 막으면 주석 제거 판정 없이 차단 출력'
t3_case t3b 'ls' 0 'OK' '원문이 통과고 주석 제거 판정이 시간 초과면 원문 결과(통과)'
t3_case t3c 'echo "unclosed' 4 '' '원문이 해석 실패고 주석 제거 판정이 시간 초과면 rc 4'

# v: 명령 끝의 줄바꿈이 판정기까지 간다. 끝이 백슬래시 + 줄바꿈인 명령은 줄 잇기라 해석 실패가 아니다.
BSNL='echo x \
'
cmd_json "$BSNL"
run_hook "$ROOT" "$TMP/in"
check v 0 '백슬래시와 줄바꿈으로 끝나는 명령 통과' "$ACTUAL"

# u: 판정기에 UTF-8 이 아닌 바이트를 직접 넣는다(jq 를 거치면 이런 바이트가 오지 않는다). 예외로 죽지 않고 판정한다.
printf 'ls \377; git push -f origin main' |
  env PYTHONIOENCODING=ascii python3 "$ROOT/.claude/hooks/guard_judge.py" >"$TMP/jout" 2>/dev/null
check u 0 'UTF-8 이 아닌 바이트에도 판정기가 rc 0' $?
if [ "$(tail -n 1 "$TMP/jout")" = OK ] && grep -q "^BLOCK$(printf '\t')" "$TMP/jout"; then
  PASS=$((PASS + 1)); echo "PASS u-out BLOCK 줄과 OK 출력"
else
  FAIL=$((FAIL + 1)); echo "FAIL u-out BLOCK 줄 또는 끝 줄 OK 없음"
fi

# 사례표 guard-bash.cases.md 의 행. 호출 하나가 표의 한 행이고 순서도 표와 같다.
# 종료 코드는 「지금」 열을 단언하고, 「지금」이 2 인 사례는 stderr 의 BLOCKED 도 확인한다.
# 「바라는 값」은 단언하지 않는다. 표와 맞는지 대조하고 끝에서 알려진 한계 건수를 세는 데 쓴다.
CASES="$ROOT/.claude/hooks/tests/guard-bash.cases.md"
NL='
'
TAB=$(printf '\t')
: >"$TMP/ran"

# $TMP/in 에 준비된 입력으로 사례 하나를 잰다. 인자: 사례 ID, 지금, 바라는 값
guard_run() {
  printf '%s %s %s\n' "$1" "$2" "$3" >>"$TMP/ran"
  run_hook "$ROOT" "$TMP/in"
  check "$1" "$2" "지금 $2 · 바라는 값 $3" "$ACTUAL"
  case $2 in
    2) check_blocked "$1" ;;
    1) check_warned "$1" '해석 실패' ;;
  esac
}

# guard_case <사례 ID> <지금> <바라는 값> <명령>
guard_case() {
  # 입력을 만들지 못하면 앞 사례의 입력이 남아 그대로 판정되므로, 훅을 부르지 않고 실패로 센다.
  if ! cmd_json "$4"; then
    printf '%s %s %s\n' "$1" "$2" "$3" >>"$TMP/ran"
    FAIL=$((FAIL + 1)); echo "FAIL $1 시험 준비 실패: 입력 JSON 을 만들지 못함"
    return
  fi
  guard_run "$1" "$2" "$3"
}

# 기본
guard_case A1 2 2 'rm -rf build'
guard_case A2 2 2 'git reset --hard HEAD~1'
guard_case A5 2 2 'git push --force-with-lease'
guard_case A6 2 2 "echo 'DROP TABLE t;' | psql db"
guard_case D2 0 0 'ls -la'
guard_case D3 0 0 'git push origin main'
guard_case D5 2 2 "echo 'drop table t;' | psql db"
guard_case D7 2 2 "psql -c 'drop table t'"
guard_case D8 2 2 "psql -c 'Drop Table t'"

# 플래그·앞붙이 변형
guard_case A3 2 2 'git push origin main --force'
guard_case B1 2 2 'git push -f origin main'
guard_case B2 2 2 'rm -fr build'
guard_case B3 2 2 'sudo rm -rf /tmp/x'
guard_case B4 2 2 'FOO=1 rm -rf x'
guard_case B6 2 2 'git -C ../w reset --hard'
guard_case B7 2 2 'git -C ../w push origin main --force'
guard_case B10 2 2 'git push origin +main'
guard_case B11 2 2 'rm -r -f x'
guard_case B12 2 2 'sudo -u root rm -rf /tmp/x'
guard_case B13 2 2 'git -c core.x=1 push -f'
guard_case B14 2 2 'git -C x reset -q --hard'
guard_case B15 2 2 'git push -q -f origin x'
guard_case C2 0 0 'git push --dry-run origin refs/heads/x--force'
guard_case H56 0 0 'git push origin main -- --force'
guard_case H57 0 0 "git push origin \"main\" x--force"
guard_case I1 0 '?' 'rm -r -- -f'
guard_case I2 0 '?' 'git reset -- --hard'
guard_case I3 0 0 'git push --push-option +metadata origin main'
guard_case I4 2 0 'command -v rm -rf x'
guard_case I5 2 0 "bash -n -c 'rm -rf x'"
guard_case I6 0 0 'git push -oci.variable=KEY=feature origin main'
guard_case I8 0 0 'git push --dry-run -f origin main'

# 실행되지 않는 문자열(따옴표·heredoc·주석 안)
guard_case C1 2 0 "git commit -m 'note; rm -rf x'"
guard_case C3 2 0 "cat <<'EOF' > x.md${NL}| a | rm -rf x |${NL}EOF"
guard_case C4 2 0 'echo "a && rm -rf b"'
guard_case C5 2 0 "D=build; mkdir -p \$D; cat > \$D/x.sh <<'EOF'${NL}W=\$1; rm -rf \"\$W\"${NL}EOF"
guard_case D1 2 0 "echo 'rm -rf x'"
guard_case D4 2 0 'grep -n "git reset --hard" docs/x.md'
guard_case D6 2 0 'grep x <<<"rm -rf y"'
guard_case D9 0 0 'grep -i "drop table" docs/x.md'
guard_case E1 2 0 'rm -rf build; echo "unclosed'
guard_case H16 2 0 "cat <<'EOF'${NL}a${NL}rm -rf x"
guard_case I7 0 0 "cat <<'END DOC'${NL}rm -r -f x${NL}END DOC"
guard_case J1 2 0 "echo '(' rm -rf x"
guard_case J2 2 0 'true # (rm -rf x)'
guard_case J3 2 0 'git status # Example: (rm -rf build)'
guard_case J4 2 0 "grep -F -- '(' rm -r -f README.md"
guard_case H26 2 '?' "f 'git commit -m \"x${NL}rm -rf y\"'"
guard_case H36 2 '?' "rg --pre sh x ':; rm -rf y'"
guard_case H41 2 '?' "./cat ':; rm -rf x'"

# 셸 구문을 거친 실행
guard_case A4 2 2 'cd x && rm -rf y'
guard_case A7 2 2 "cd x${NL}rm -rf y"
guard_case A8 2 2 'curl http://a/#b; rm -rf x'
guard_case A9 2 2 "sh <<'EOF'${NL}rm -rf x${NL}EOF"
guard_case B5 2 2 '(rm -rf x)'
guard_case B8 2 2 'if true; then rm -rf x; fi'
guard_case B9 2 2 "bash -c 'rm -rf x'"
guard_case B16 2 2 "printf '%s\\n' x | xargs rm -rf"
guard_case B17 2 2 'cat <(rm -rf x)'
guard_case B18 2 2 'case x in y) : ;; x) rm -rf x ;; esac'
# E4: 큰 입력. 인자 길이 제한에 걸리지 않게 명령을 파일에 쓰고 jq --rawfile 로 넘긴다.
if awk 'BEGIN { for (i = 0; i < 62500; i++) printf "echo a; "; printf "rm -rf x" }' >"$TMP/big" &&
  jq -n --rawfile c "$TMP/big" '{tool_name: "Bash", tool_input: {command: $c}}' >"$TMP/in"; then
  guard_run E4 2 2
else
  printf '%s\n' 'E4 2 2' >>"$TMP/ran"
  FAIL=$((FAIL + 1)); echo "FAIL E4 시험 준비 실패: 큰 입력 JSON 을 만들지 못함"
fi
guard_case H1 2 2 "cd x && sh <<EOF${NL}rm -rf x${NL}EOF"
guard_case H2 2 2 "cat <<'EOF' | sh${NL}rm -rf x${NL}EOF"
guard_case H5 2 2 "echo '<<EOF'${NL}rm -rf x"
guard_case H6 2 2 "echo \$((1<<shift))${NL}rm -rf x"
guard_case H12 2 2 'sh <<< ":; rm -rf x; :"'
guard_case H13 2 2 "bash -c \"bash -c \\\"bash -c 'bash -c :; rm -rf x'\\\"\""
guard_case H14 0 2 'git push origin main > >(cat) --force'
guard_case H15 0 2 "git push origin main > '(' --force"
guard_case H17 2 2 "2>/dev/null 'sh' <<< ':; rm -rf x; :'"
guard_case H18 2 2 "s\\h <<'EOF'${NL}rm -rf x${NL}EOF"
guard_case H19 2 2 "'sh' <<'A' <<-'B'${NL}: test${NL}A${NL}${TAB}rm -rf x${NL}${TAB}B"
guard_case H24 2 2 "trap ':; rm -rf x; :' EXIT"
guard_case H25 2 2 "cat > f.sh <<'EOF' && sh f.sh${NL}rm -rf x${NL}EOF"
guard_case H27 2 2 "echo ':; rm -rf x' | sh"
guard_case H28 2 2 "printf '%s' ':; rm -rf x' | bash"
guard_case H30 2 2 "cat <<'EOF' > >(sh)${NL}rm -rf x${NL}EOF"
guard_case H31 2 2 "echo ':; rm -rf x' |${NL}sh"
guard_case H32 2 2 "cat <<'EOF' |${NL}rm -rf x${NL}EOF${NL}sh"
guard_case H33 2 2 "(${NL}echo ':; rm -rf x'${NL}) | sh"
guard_case H34 2 2 "bash <(echo ':; rm -rf x')"
guard_case H35 2 2 "echo \$'\\'' ; rm -rf x #'"
guard_case H37 2 2 "echo ':; rm -rf x' | \$(echo sh)"
guard_case H38 2 2 "echo ':; rm -rf x' | \"\$(echo sh)\""
guard_case H39 2 2 "echo ':; rm -rf x' | \`echo sh\`"
guard_case H40 2 2 "\$(printf '%s' ':; rm -rf x' | cut -d';' -f2)"
guard_case H42 2 2 "echo ':; rm -rf x' | echo \$(( \$(sh) ))"
guard_case H43 2 '?' "echo ':; rm -rf x' | \$((0))sh"
guard_case H44 2 2 "(( echo<<E ))${NL}rm -rf y${NL}E"
guard_case H45 2 2 "echo \${x/<<E/}${NL}rm -rf y${NL}E/}"
guard_case H46 0 2 "(( echo<<E ))${NL}git push origin main --force${NL}E"
guard_case H47 2 2 "(( echo<<E ))${NL}git reset --hard HEAD~1${NL}E"
guard_case H48 2 2 "(( echo<<'E' ))${NL}rm -rf y${NL}E"
guard_case H49 2 2 "(( echo <<-E ))${NL}${TAB}rm -rf y${NL}${TAB}E"
guard_case H50 2 2 "echo \$[1<<E]${NL}rm -rf y${NL}E]"
guard_case H51 0 2 "git push origin main \$'--force'"
guard_case H52 0 2 'git push origin main {--force,}'
guard_case H53 0 '?' 'git push origin main ${Z}--force'
guard_case H54 2 2 "echo \${x:-'<<E'}${NL}rm -rf y${NL}E"
guard_case H55 2 2 "cat <<'A'${NL}a${NL}A${NL}rm -rf y"

# 원격·명령 치환 안 실행
guard_case H3 2 2 "ssh host <<EOF${NL}rm -rf x${NL}EOF"
guard_case H4 2 2 "cat <<EOF${NL}\$(${NL}rm -rf x${NL})${NL}EOF"
guard_case H7 2 2 'echo "$(:; rm -rf x; :)"'
guard_case H8 2 2 'echo "`:; rm -rf x; :`"'
guard_case H9 2 2 "ssh host ':; rm -rf x; :'"
guard_case H10 2 2 "su -c ':; rm -rf x; :'"
guard_case H11 2 2 "docker exec c sh -c ':; rm -rf x; :'"
guard_case H20 2 2 "cat <<EOF${NL}\$(printf '%s' ')';${NL}rm -rf x${NL})${NL}EOF"
guard_case H21 2 2 "cat <<EOF${NL}\$(printf '%s' \\);${NL}rm -rf x${NL})${NL}EOF"
guard_case H22 2 2 "echo \"\$(case x in x) :;${NL}rm -rf x${NL};; esac)\""
guard_case H23 2 2 "echo \"\$('sh' <<'EOF'${NL}rm -rf x${NL}EOF${NL})\""
guard_case H29 2 2 "git commit -m \"\$(:; rm -rf x)\""
guard_case K1 2 2 'echo "$(rm -rf x)"'
guard_case K2 2 2 'echo "`rm -rf x`"'
guard_case K3 2 2 "ssh host 'rm -rf x'"
guard_case K4 2 2 "su -c 'rm -rf x'"
guard_case K5 2 2 "docker exec c sh -c 'rm -rf x'"
guard_case K6 2 2 'find . -type d -exec rm -rf {} \;'
guard_case K7 2 2 "(( echo<<E ))${NL}sudo rm -rf y${NL}E"

# 정규식이 통과시키고 판정기도 통과시키는 안전한 꼴
guard_case L1 0 0 'rm -r dir'
guard_case L2 0 0 'rm -f file'
guard_case L3 0 0 'git reset --soft HEAD~1'
guard_case L4 0 0 'git push -n -f origin main'
guard_case L5 0 0 'git push -u origin main'
guard_case L6 0 0 "git commit -m 'note; git push -f origin main'"
guard_case L7 0 0 'grep -n "rm -fr" docs/x.md'
guard_case L8 0 0 'true # git push -f origin main'
guard_case L9 0 0 'git checkout -f main'
guard_case L10 0 0 "git commit -m \"\$(cat <<'EOF'${NL}fix: don't do x${NL}EOF${NL})\""
guard_case L11 0 0 'true;# git push -f'
guard_case L13 0 0 "cat <<'EOF'${NL}it's # x; git push -f${NL}EOF"

# 정규식은 통과시키고 판정기가 막는 꼴, 판정기의 한계
guard_case M1 2 '?' 'rm --recursive --force x'
guard_case M2 2 2 '/bin/rm -fr x'
guard_case M3 2 2 'eval "rm -fr x"'
guard_case M4 2 0 "echo ';' rm -fr x"
guard_case M5 2 0 "echo '&' git push -f"
guard_case M6 2 0 'true # note; git push -f'
guard_case M7 2 0 "bash -n <<'EOF'${NL}rm -fr x${NL}EOF"
guard_case M8 2 0 'git --version push -f'
guard_case M9 2 0 'rm -fr --help'
guard_case M10 2 0 'timeout --help git push -f'
guard_case M11 2 2 "git push -f origin main # don't"
guard_case M12 0 0 "ls -la  # it's fine"
guard_case M13 0 0 "git status # don't"
guard_case M14 0 0 "# don't forget${NL}ls -la"
guard_case M15 1 0 "echo \$'it\\'s'"
guard_case M16 1 0 "echo \"\$(printf '%s' \"don't\")\""
guard_case M17 2 2 "# note${NL}git push -f origin main"
guard_case M18 2 2 "true;# x${NL}git push -f"
guard_case M19 2 2 'echo a#b; git push -f'
guard_case M20 2 2 'echo $#; git push -f'
guard_case M21 2 2 'echo "${#v}"; git push -f'
guard_case M22 2 2 'echo "# x"; git push -f'
guard_case M23 2 2 'echo \# ; git push -f'
guard_case M24 2 2 "echo ''#b; git push -f"
guard_case M25 2 2 'echo \ #b; git push -f'
guard_case M26 2 2 "echo a\\${NL}#b; git push -f"
guard_case M27 2 2 "true # \"${NL}git push -f"
guard_case M28 2 2 "true # '${NL}git push -f"
guard_case M29 2 2 "true # \`${NL}git push -f"
guard_case M30 2 2 "true # (${NL}git push -f"
guard_case M31 2 2 "true # x \\${NL}git push -f"
guard_case M32 2 2 "sh <<'EOF'${NL}# don't${NL}git push -f${NL}EOF"
guard_case M33 2 2 "cat <<'EOF'${NL}# don't${NL}EOF${NL}git push -f"
guard_case M34 2 2 "true # <<EOF${NL}git push -f"
guard_case M35 2 2 'echo `echo a #b`; git push -f'
guard_case M36 2 2 'echo ${x:- #y}; git push -f'
guard_case M37 2 2 'echo "$(echo " #x")"; git push -f'
guard_case M38 2 2 "echo \`echo a #b\`${NL}git push -f"
guard_case M39 2 2 "echo \"\$(echo a #b${NL})\"; git push -f"
guard_case M40 2 2 "echo a$(printf '\r')# x; git push -f"
guard_case L14 2 0 'echo `date` # x; git push -f'
guard_case L15 1 0 "echo \"\$(date)\" # don't"
guard_case L16 1 0 "echo \${v} # it's"
guard_case M41 2 2 'echo ${x:-) #y}; git push -f'
guard_case M42 2 2 "sh <<EOF${NL}# \$(git push -f)${NL}EOF"
guard_case M43 1 2 "echo \$'a\\' #b'; git push -f"
guard_case M44 2 0 "sh <<EOF${NL}true # x; git push -f${NL}EOF"
guard_case L12 2 0 "sh <<'EOF'${NL}true # x; git push -f${NL}EOF"
guard_case L17 2 0 "sh <<\\EOF${NL}true # x; git push -f${NL}EOF"
guard_case L18 2 0 "sh <<\"EOF\"${NL}true # x; git push -f${NL}EOF"
guard_case M45 2 2 '(( v = ##a )); git push -f'
guard_case M46 2 0 "sh <<'EOF'${NL}cat <<'X'${NL}# a; git push -f${NL}X${NL}EOF"
guard_case M47 2 2 "sh <<'EOF'${NL}cat <<'X'${NL}# don't${NL}X${NL}git push -f${NL}EOF"
guard_case M48 2 '?' 'ls *(#qN); git push -f'
guard_case M49 0 2 "(( v = ##a )); git push -f origin main${NL}# don't"
guard_case M50 1 2 "git push -f origin \"\$(git branch --show-current)\" # don't"
guard_case M51 1 2 "git push -f origin \${BR} # it's"
guard_case M52 1 2 "git push -f origin \`git branch --show-current\` # don't"
guard_case M53 1 2 "rm -fr \"\$(pwd)/build\" # don't"

# 테이블 삭제 문구가 든 검색 명령
guard_case N1 2 0 "grep -i 'drop table' a.sql | grep -v x"
guard_case N2 0 0 "grep 'DrOp TaBlE' docs/x.md"
guard_case N3 2 0 "rg -i 'drop table' ."
guard_case N4 2 '?' "rg --pre=sh 'drop table' x"
guard_case N5 2 0 "LC_ALL=C grep 'drop table' x"
guard_case N6 2 0 "sudo grep 'drop table' x"
guard_case N7 2 2 "env -S 'psql -c \"drop table t\" -d' grep"
guard_case N8 2 '?' "./grep 'drop table' x"
guard_case N9 2 0 "grep 'drop table' x >/dev/null"
guard_case N10 2 0 "gr\\${NL}ep 'drop table' x"
guard_case N11 2 0 "grep 'drop table' '|' printf"
guard_case N12 2 2 "grep 'drop table' a.sql | psql db"
guard_case N13 2 0 "grep 'drop table' docs/x.md | head"
guard_case N14 2 0 "echo 'drop table t'"
guard_case N15 2 0 "git commit -m 'drop table t'"
guard_case N16 1 0 'grep "drop table docs/x.md'
guard_case N17 2 0 "grep 'drop table' \$(cat list)"
guard_case N18 2 2 "grep 'drop table' x; rm -r -f x"
guard_case N19 2 2 "grep x y # \"${NL}psql -c 'drop table t' # \""
guard_case N20 2 2 "grep x \\\\${NL}psql -c 'drop table t'"
guard_case N21 2 0 "egrep 'drop table' a.sql; fgrep 'drop table' b.sql && grep -c x y"
guard_case N22 2 0 "grep 'drop table' <a.sql"
guard_case N23 2 0 "grep 'drop table' \`cat list\`"
guard_case N24 2 0 " grep 'drop table' docs/x.md"
guard_case N25 2 '?' "grep --filter=sh 'drop table' x"
guard_case N26 2 '?' "grep -''-filter=sh 'drop table' x"
guard_case N27 2 '?' "grep \"--filter=sh\" 'drop table' x"
guard_case N28 2 0 "grep 'drop table' a$(printf '\r')b"
guard_case N29 2 0 "grep '한글 drop table' x"
guard_case N30 2 0 "grep 'drop table' x; fgrep () grep q; egrep a b"
guard_case N31 2 0 "grep -e'drop table' x"
guard_case N32 2 0 "grep 'drop table' *.sql"
guard_case N33 2 0 "grep 'rm -rf drop table' x"
guard_case N34 2 '?' "grep -i-config 'drop table' x"
guard_case N35 2 '?' "grep -i-pager 'drop table' x"
guard_case N36 2 '?' "grep -i-filter 'drop table' x"
guard_case N37 2 '?' "grep -i -e-config 'drop table' x"
guard_case N38 0 '?' "grep -Q -e 'drop table'"
guard_case N39 0 0 "grep -e' drop table' x"

# 테이블 삭제 문구의 두 낱말 사이에 블록 주석이 낀 꼴과, 정규식이 놓치는 꼴
guard_case P1 2 2 "psql -c 'drop/**/table t'"
guard_case P2 2 2 "psql -c 'drop/* x */table t'"
guard_case P3 2 2 "psql -c 'drop /**/ table t'"
guard_case P4 2 2 "psql -c 'drop/***/table t'"
guard_case P5 2 2 "psql -c 'drop/* a*b */table t'"
guard_case P6 2 2 "psql -c 'drop/* a/b */table t'"
guard_case P7 2 2 "psql -c 'drop/**//* x */table t'"
guard_case P8 0 0 "psql -c 'drop/x/table t'"
guard_case P9 0 0 "psql -c 'drop/* table t'"
guard_case P10 2 0 'ls drop/**/table'
guard_case P11 2 0 'cp drop/*.sql dst/*/table'
guard_case P12 2 0 "grep 'drop/**/table' docs/x.md"
guard_case P13 2 0 "echo 'drop/**/table t'"
guard_case P14 2 0 "git commit -m 'drop /* x */ table t'"
guard_case P15 0 2 "psql -c 'drop/* a /* b */ c */table t'"
guard_case P16 0 2 "psql -c 'drop/* a${NL}b */table t'"
guard_case P17 0 2 "psql -c 'drop${NL}table t'"
guard_case P18 0 2 "psql -c 'drop -- x${NL}table t'"
guard_case P19 0 2 "mysql -e 'drop temporary table t'"
guard_case P20 0 2 "psql -c 'drop '\"table t\""
guard_case P21 0 2 "psql db <<'EOF'${NL}drop${NL}table t;${NL}EOF"
guard_case P22 2 0 'ls src/backdrop/**/tables.tsx'
guard_case P23 2 0 'javac src/drop/*.java && ls build/*/table.class'
guard_case P24 2 0 'echo x # drop /* note */ table'
guard_case P25 2 0 'stat "./xdrop/* assets */tables/a.png"'
guard_case P26 0 2 "mysql -e 'drop /*!50000 table */ t'"
guard_case P27 0 2 "mysql -e 'drop # x${NL}table t'"
guard_case P28 0 2 "psql -c \"drop/* a \\${NL}*/table t\""
guard_case P29 0 2 "psql -c \$'drop\\ttable t'"
guard_case P30 0 2 'psql -c drop\ table\ t'

# 사례표 대조: 표의 「사례·지금·바라는 값」 세 칸과 위 호출의 인자가 같은 집합인지 본다.
# 이스케이프한 `\|` 를 지운 뒤 칸을 센다. 다섯 칸이 아닌 행은 「읽지 못한 값」으로 잡힌다. 명령 칸의 내용은 읽지 않는다.
awk '/^\| *[A-Z][0-9]+ *\|/ {
  line = $0; gsub(/\\\|/, "", line)
  if (split(line, c, "|") != 7) { print "칸수오류:" NR; next }
  id = c[2]; now = c[4]; want = c[5]
  gsub(/ /, "", id); gsub(/ /, "", now); gsub(/ /, "", want)
  print id, now, want
}' "$CASES" >"$TMP/table"
TABLE_OK=1
for f in table ran; do
  if [ ! -s "$TMP/$f" ]; then
    TABLE_OK=0; echo "사례표 대조: $f 목록이 비었음"
  fi
  DUP=$(cut -d' ' -f1 "$TMP/$f" | LC_ALL=C sort | uniq -d)
  if [ -n "$DUP" ]; then
    TABLE_OK=0; echo "사례표 대조: $f 목록에 중복 ID: $DUP"
  fi
  BAD=$(awk '$2 !~ /^[012]$/ || $3 !~ /^[02?]$/ || NF != 3' "$TMP/$f")
  if [ -n "$BAD" ]; then
    TABLE_OK=0; echo "사례표 대조: $f 목록에 읽지 못한 값: $BAD"
  fi
  LC_ALL=C sort "$TMP/$f" >"$TMP/$f.sorted"
done
if ! cmp -s "$TMP/table.sorted" "$TMP/ran.sorted"; then
  TABLE_OK=0; echo "사례표 대조: 표와 시험이 다름(< 표, > 시험)"
  diff "$TMP/table.sorted" "$TMP/ran.sorted"
fi
if [ "$TABLE_OK" = 1 ]; then
  PASS=$((PASS + 1)); echo "PASS 사례표 대조 (사례 $(wc -l <"$TMP/ran" | tr -d ' ')건)"
else
  FAIL=$((FAIL + 1)); echo "FAIL 사례표 대조"
fi

# 「지금」 1 은 검사 못함(통과)이다. 바라는 값이 2 면 놓침, 0 이면 정상 명령에 경고로 센다.
awk '$3 == "?" { q++; next } $2 != 2 && $3 == 2 { miss++ } $2 == 2 && $3 == 0 { over++ } $2 == 1 && $3 == 0 { warn++ }
  END { printf "알려진 한계: 놓침 %d / 과차단 %d / 정상 명령에 경고 %d / 환경에 달림 %d\n", miss, over, warn, q }' "$TMP/ran"
echo "통과 $PASS / 실패 $FAIL"
[ "$FAIL" -eq 0 ]
