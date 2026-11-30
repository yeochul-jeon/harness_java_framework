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

# a~e: 명령별 판정
case_cmd() {
  cmd_json "$2"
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

# l: 경로에 공백
SPACED="$TMP/a b"
if ! { mkdir -p "$SPACED/.claude/hooks" && cp "$ROOT/.claude/hooks/guard-bash.sh" "$SPACED/.claude/hooks/guard-bash.sh"; }; then
  FAIL=$((FAIL + 1)); echo "FAIL l 시험 준비 실패"
else
  cmd_json 'rm -rf /tmp/x'
  run_hook "$SPACED" "$TMP/in"
  check l 2 '경로에 공백이 있어도 차단' "$ACTUAL"
  check_blocked l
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
  if [ "$2" = 2 ]; then
    check_blocked "$1"
  fi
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
guard_case D5 0 2 "echo 'drop table t;' | psql db"

# 플래그·앞붙이 변형
guard_case A3 0 2 'git push origin main --force'
guard_case B1 0 2 'git push -f origin main'
guard_case B2 0 2 'rm -fr build'
guard_case B3 2 2 'sudo rm -rf /tmp/x'
guard_case B4 2 2 'FOO=1 rm -rf x'
guard_case B6 0 2 'git -C ../w reset --hard'
guard_case B7 0 2 'git -C ../w push origin main --force'
guard_case B10 0 2 'git push origin +main'
guard_case B11 0 2 'rm -r -f x'
guard_case B12 2 2 'sudo -u root rm -rf /tmp/x'
guard_case B13 0 2 'git -c core.x=1 push -f'
guard_case B14 0 2 'git -C x reset -q --hard'
guard_case B15 0 2 'git push -q -f origin x'
guard_case C2 0 0 'git push --dry-run origin refs/heads/x--force'
guard_case H56 0 0 'git push origin main -- --force'
guard_case H57 0 0 "git push origin \"main\" x--force"
guard_case I1 0 '?' 'rm -r -- -f'
guard_case I2 0 '?' 'git reset -- --hard'
guard_case I3 0 0 'git push --push-option +metadata origin main'
guard_case I4 2 0 'command -v rm -rf x'
guard_case I5 2 0 "bash -n -c 'rm -rf x'"
guard_case I6 0 0 'git push -oci.variable=DEPLOY_TARGET=feature origin main'
guard_case I8 0 0 'git push --dry-run -f origin main'

# 실행되지 않는 문자열(따옴표·heredoc·주석 안)
guard_case C1 2 0 "git commit -m 'note; rm -rf x'"
guard_case C3 2 0 "cat <<'EOF' > x.md${NL}| a | rm -rf x |${NL}EOF"
guard_case C4 2 0 'echo "a && rm -rf b"'
guard_case C5 2 0 "D=build; mkdir -p \$D; cat > \$D/x.sh <<'EOF'${NL}W=\$1; rm -rf \"\$W\"${NL}EOF"
guard_case D1 2 0 "echo 'rm -rf x'"
guard_case D4 2 0 'grep -n "git reset --hard" docs/x.md'
guard_case D6 2 0 'grep x <<<"rm -rf y"'
guard_case E1 2 0 'rm -rf build; echo "unclosed'
guard_case H16 2 0 "cat <<'EOF'${NL}a${NL}rm -rf x"
guard_case I7 0 0 "cat <<'END DOC'${NL}rm -r -f x${NL}END DOC"
guard_case J1 2 0 "echo '(' rm -rf x"
guard_case J2 2 0 'true # (rm -rf x)'
guard_case J3 2 0 'git status # Example: (rm -rf build)'
guard_case J4 0 0 "grep -F -- '(' rm -r -f README.md"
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
  BAD=$(awk '$2 !~ /^[02]$/ || $3 !~ /^[02?]$/ || NF != 3' "$TMP/$f")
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

awk '$3 == "?" { q++; next } $2 == 0 && $3 == 2 { miss++ } $2 == 2 && $3 == 0 { over++ }
  END { printf "알려진 한계: 놓침 %d / 과차단 %d / 환경에 달림 %d\n", miss, over, q }' "$TMP/ran"
echo "통과 $PASS / 실패 $FAIL"
[ "$FAIL" -eq 0 ]
