#!/bin/sh
# compile-gate 훅 시험. settings.json 의 Stop command 를 그대로 꺼내 실행한다.
# 실제 gradle/maven 은 돌리지 않는다. 임시 디렉터리에 정해진 종료 코드로 끝나는 가짜 wrapper 를 만든다.
#
# 사용: sh compile-gate.test.sh [프로젝트 루트] [settings.json 경로]
#   프로젝트 루트 기본값은 이 파일 기준 ../../.. , settings.json 기본값은 <루트>/.claude/settings.json
#   HOOK_SH=<셸 경로> 를 주면 훅과 가짜 wrapper 를 그 셸로 돌린다(기본값: PATH 의 sh).

ROOT=${1:-$(CDPATH= cd -- "$(dirname -- "$0")/../../.." && pwd)}
SETTINGS=${2:-$ROOT/.claude/settings.json}
HOOK_CMD=$(jq -er '.hooks.Stop[0].hooks[0].command' "$SETTINGS") || exit 1
SH=${HOOK_SH:-$(command -v sh)}
TMP=$(mktemp -d) || exit 1
trap 'rm -rf "$TMP"' EXIT
trap 'exit 1' INT TERM

# 훅 커맨드와 훅 안의 「sh ./gradlew」가 PATH 에서 찾는 sh 를 $SH 로 고정한다.
mkdir "$TMP/bin" && ln -s "$SH" "$TMP/bin/sh" || exit 1

PASS=0
FAIL=0

ok() { PASS=$((PASS + 1)); printf '%s\n' "PASS $1"; }
ng() { FAIL=$((FAIL + 1)); printf '%s\n' "FAIL $1"; }

# check <이름> <기대 코드> <설명>  — ACTUAL 과 비교
check() {
  if [ "$ACTUAL" = "$2" ]; then ok "$1 $3"; else ng "$1 기대 $2 실제 $ACTUAL ($3)"; fi
}
# 훅 stderr 에 문구가 있는지 / 없는지 (고정 문자열)
err_has() {
  if grep -qF -- "$2" "$TMP/err"; then ok "$1-stderr 「$2」 출력"; else ng "$1-stderr 「$2」 없음"; fi
}
# 훅 stdout 은 항상 비어야 한다(stdout 내용은 훅 판정을 바꿀 수 있다).
out_empty() {
  if [ -s "$TMP/out" ]; then ng "$1-stdout 비어 있지 않음"; else ok "$1-stdout 비어 있음"; fi
}
err_empty() {
  if [ -s "$TMP/err" ]; then ng "$1-stderr 비어 있지 않음"; else ok "$1-stderr 비어 있음"; fi
}
called() {
  if [ -f "$2" ]; then ok "$1 $3 호출됨"; else ng "$1 $3 호출 흔적 없음"; fi
}
not_called() {
  if [ -f "$2" ]; then ng "$1 $3 호출됨"; else ok "$1 $3 호출 안 됨"; fi
}
# 차단 출력: rc 0, stderr 비어 있음, stdout 이 JSON 객체 정확히 한 개이고 decision 이 block, reason 이 문자열.
# reason 을 $TMP/reason 에 풀어 둔다.
blocked() {
  check "$1" 0 "$2"
  err_empty "$1"
  if jq -es 'length == 1 and (.[0] | type == "object" and .decision == "block" and (.reason | type == "string"))' "$TMP/out" >/dev/null 2>&1; then
    ok "$1-stdout block JSON 한 개"
  else
    ng "$1-stdout block JSON 한 개가 아님"
  fi
  jq -r '.reason' "$TMP/out" >"$TMP/reason" 2>/dev/null
}
# reason 에 문구가 있는지 (고정 문자열)
reason_has() {
  if grep -qF -- "$2" "$TMP/reason"; then ok "$1-reason 「$2」 있음"; else ng "$1-reason 「$2」 없음"; fi
}

# 호출 흔적 파일에 적힌 인자가 기대와 같은지
args_are() {
  if [ "$(cat "$2" 2>/dev/null)" = "$3" ]; then ok "$1 인자 「$3」"; else ng "$1 인자 기대 「$3」 실제 「$(cat "$2" 2>/dev/null)」"; fi
}

# 가짜 프로젝트 디렉터리를 만든다. 대상 루트에 훅 스크립트가 있으면 같은 상대 경로로 복사한다.
# (스크립트가 없는 판은 settings.json 의 인라인 커맨드만으로 돈다)
new_proj() {
  mkdir -p "$1/.claude/hooks" || return 1
  if [ -f "$ROOT/.claude/hooks/compile-gate.sh" ]; then
    cp "$ROOT/.claude/hooks/compile-gate.sh" "$1/.claude/hooks/compile-gate.sh" || return 1
  fi
}

# 가짜 wrapper. 인자: 경로, 종료 코드. 셸 내장 명령만 쓴다.
# 실행된 디렉터리에 <이름>.called 를 남기고(내용 = 받은 인자), stdout·stderr 에 서로 다른 표식을 낸다.
make_wrapper() {
  cat >"$1" <<EOF
echo "\$*" >"./${1##*/}.called"
echo 'FAKE-OUT: Foo.java:3: error: cannot find symbol'
echo 'FAKE-ERR: BUILD FAILED' >&2
exit $2
EOF
}

input() {
  printf '%s' "$1" >"$TMP/in"
}
stop_json() {
  jq -n --arg cwd "$1" --argjson active "$2" \
    '{session_id: "s", cwd: $cwd, hook_event_name: "Stop", stop_hook_active: $active}' >"$TMP/in"
}

# 훅 실행 결과를 ACTUAL(종료 코드)·$TMP/out·$TMP/err 에 둔다.
# 인자: CLAUDE_PROJECT_DIR, 프로세스 작업 디렉터리, [PATH]
run_hook() {
  (cd "$2" && PATH="${3:-$TMP/bin:$PATH}" CLAUDE_PROJECT_DIR="$1" "$SH" -c "$HOOK_CMD") <"$TMP/in" >"$TMP/out" 2>"$TMP/err"
  ACTUAL=$?
}

# 기본 사례는 CLAUDE_PROJECT_DIR · 프로세스 작업 디렉터리 · 입력 cwd 를 같은 디렉터리로 맞춘다.
run_same() {
  run_hook "$1" "$1"
}

# a~c: 컴파일 실패 → 차단(exit 0 + stdout 의 block JSON), 컴파일 출력은 reason 에
case_fail() {
  d="$TMP/$1"
  new_proj "$d" && make_wrapper "$d/$2" "$3" || { ng "$1 시험 준비 실패"; return; }
  stop_json "$d" false
  run_same "$d"
  blocked "$1" "$4"
  reason_has "$1" 'FAKE-OUT: Foo.java:3: error: cannot find symbol'
  reason_has "$1" 'FAKE-ERR: BUILD FAILED'
  called "$1" "$d/$2.called" "$2"
}
case_fail a gradlew 1 'gradlew rc 1 → 차단'
case_fail b gradlew 7 'gradlew rc 7 → 차단'
case_fail c mvnw 1 'mvnw rc 1 → 차단'
args_are c "$TMP/c/mvnw.called" '-q test-compile'

# d: 컴파일 성공 → 통과, 출력 없음(가짜 wrapper 는 rc 0 이어도 표식을 낸다)
d="$TMP/d"
if new_proj "$d" && make_wrapper "$d/gradlew" 0; then
  stop_json "$d" false
  run_same "$d"
  check d 0 'gradlew rc 0 → 통과'
  out_empty d
  err_empty d
  called d "$d/gradlew.called" gradlew
  args_are d "$d/gradlew.called" '-q compileJava compileTestJava'
else
  ng 'd 시험 준비 실패'
fi

# e: stop_hook_active 가 true 면 wrapper 를 부르지 않고 통과
d="$TMP/e"
if new_proj "$d" && make_wrapper "$d/gradlew" 1; then
  stop_json "$d" true
  run_same "$d"
  check e 0 'stop_hook_active true → 통과'
  not_called e "$d/gradlew.called" gradlew
  out_empty e
else
  ng 'e 시험 준비 실패'
fi

# f: wrapper 없음 → 통과
d="$TMP/f"
if new_proj "$d"; then
  stop_json "$d" false
  run_same "$d"
  check f 0 'wrapper 없음 → 통과'
  out_empty f
else
  ng 'f 시험 준비 실패'
fi

# g: gradlew·mvnw 둘 다 있으면 gradlew 만 호출
d="$TMP/g"
if new_proj "$d" && make_wrapper "$d/gradlew" 0 && make_wrapper "$d/mvnw" 1; then
  stop_json "$d" false
  run_same "$d"
  check g 0 '둘 다 있음 → gradlew 결과(rc 0)를 따름'
  called g "$d/gradlew.called" gradlew
  not_called g "$d/mvnw.called" mvnw
else
  ng 'g 시험 준비 실패'
fi

# h~m: 읽지 못한 입력은 경고 후 통과(exit 1). 컴파일은 돌리지 않는다.
case_bad() {
  d="$TMP/$1"
  new_proj "$d" && make_wrapper "$d/gradlew" 1 || { ng "$1 시험 준비 실패"; return; }
  run_same "$d"
  check "$1" 1 "$2"
  err_has "$1" '검사하지 못했습니다'
  out_empty "$1"
  not_called "$1" "$d/gradlew.called" gradlew
}
input '{not json'; case_bad h '깨진 JSON'
: >"$TMP/in"; case_bad i '빈 stdin'
input '"문자열"'; case_bad j '객체가 아닌 입력'
input '{"hook_event_name":"Stop"}'; case_bad k 'stop_hook_active 없음'
input '{"hook_event_name":"Stop","stop_hook_active":"true"}'; case_bad m 'stop_hook_active 가 문자열'
# t, u: 값 하나를 낸 뒤 jq 가 실패하는 잘린 입력
input '{"stop_hook_active":true}{'; case_bad t '잘린 입력(true 뒤)'
input '{"stop_hook_active":false}{'; case_bad u '잘린 입력(false 뒤)'

# n: jq 없음. settings.json 읽기는 위에서 끝났고, 훅 실행 때만 PATH 를 바꾼다.
#    훅 커맨드가 sh 를 PATH 에서 찾으므로 sh 만 링크한다.
d="$TMP/n"
NOJQ="$TMP/nojq"
if ! { new_proj "$d" && make_wrapper "$d/gradlew" 1 && mkdir "$NOJQ" && ln -s "$SH" "$NOJQ/sh"; }; then
  ng 'n 시험 준비 실패'
elif env PATH="$NOJQ" "$SH" -c 'command -v jq' >/dev/null 2>&1; then
  ng 'n 시험 준비 실패: 임시 PATH 에서 jq 가 보임'
else
  stop_json "$d" false
  run_hook "$d" "$d" "$NOJQ"
  check n 1 'jq 없음'
  err_has n 'jq'
  err_has n '검사하지 못했습니다'
  out_empty n
  not_called n "$d/gradlew.called" gradlew
fi

# o: 빌드 위치. CLAUDE_PROJECT_DIR · 프로세스 작업 디렉터리 · 입력 cwd 가 서로 다르면
#    CLAUDE_PROJECT_DIR 의 wrapper 만 호출한다.
d="$TMP/o"
if new_proj "$d" && make_wrapper "$d/gradlew" 1 \
  && mkdir "$TMP/o-proc" "$TMP/o-cwd" && make_wrapper "$TMP/o-proc/gradlew" 0 && make_wrapper "$TMP/o-cwd/gradlew" 0; then
  stop_json "$TMP/o-cwd" false
  run_hook "$d" "$TMP/o-proc"
  blocked o 'CLAUDE_PROJECT_DIR 에서 컴파일'
  called o "$d/gradlew.called" 'CLAUDE_PROJECT_DIR 의 gradlew'
  not_called o "$TMP/o-proc/gradlew.called" '프로세스 작업 디렉터리의 gradlew'
  not_called o "$TMP/o-cwd/gradlew.called" '입력 cwd 의 gradlew'
else
  ng 'o 시험 준비 실패'
fi

# p: 경로에 공백
d="$TMP/p q"
if new_proj "$d" && make_wrapper "$d/gradlew" 1; then
  stop_json "$d" false
  run_same "$d"
  blocked p '경로에 공백이 있어도 차단'
  reason_has p 'FAKE-ERR: BUILD FAILED'
else
  ng 'p 시험 준비 실패'
fi

# q: 긴 출력은 끝 200줄만 전달한다(가짜 wrapper 가 300줄을 낸다)
d="$TMP/q"
if new_proj "$d" && cat >"$d/gradlew" <<'EOF'
i=1
while [ "$i" -le 300 ]; do
  echo "LINE-$i-END"
  i=$((i + 1))
done
exit 1
EOF
then
  stop_json "$d" false
  run_same "$d"
  blocked q '300줄 출력 → 차단'
  reason_has q 'LINE-300-END'
  reason_has q 'LINE-101-END'
  n=$(grep -c '^LINE-[0-9]*-END$' "$TMP/reason")
  if [ "$n" = 200 ]; then ok 'q-reason 컴파일 출력 200줄'; else ng "q-reason 컴파일 출력 기대 200줄 실제 ${n}줄"; fi
  n=$(grep -c '' "$TMP/reason")
  if [ "$n" = 201 ]; then ok 'q-reason 머리말 1줄 + 200줄'; else ng "q-reason 전체 기대 201줄 실제 ${n}줄"; fi
else
  ng 'q 시험 준비 실패'
fi

# r, s, w: 출력 내용이 차단 판정이나 JSON 을 깨지 않는다. 인자: 이름, wrapper rc, 설명, 확인할 문구(없으면 생략)
#    wrapper 본문은 stdin 으로 받는다.
case_text() {
  d="$TMP/$1"
  new_proj "$d" && cat >"$d/gradlew" || { ng "$1 시험 준비 실패"; return; }
  echo "exit $2" >>"$d/gradlew"
  stop_json "$d" false
  run_same "$d"
  blocked "$1" "$3"
  if [ -n "$4" ]; then reason_has "$1" "$4"; fi
}
case_text r 7 '「파일 없음」 문구 + rc 7 → 차단' 'foo.java: No such file or directory' <<'EOF'
echo 'foo.java: No such file or directory' >&2
EOF
case_text s 1 '큰따옴표·역슬래시·한글 → 유효한 JSON' 'error: "기호"를 찾을 수 없습니다 C:\src\Foo.java \n' <<'EOF'
printf '%s\n' 'error: "기호"를 찾을 수 없습니다 C:\src\Foo.java \n'
EOF
case_text w 1 'UTF-8 이 아닌 바이트 → 유효한 JSON' 'AFTER-BYTE' <<'EOF'
printf 'BEFORE-BYTE \377 AFTER-BYTE\n'
EOF

# v: 프로젝트 루트로 이동 실패. settings 커맨드로는 스크립트를 못 찾으므로 스크립트를 직접 실행한다.
if [ ! -f "$ROOT/.claude/hooks/compile-gate.sh" ]; then
  ng 'v 대상 루트에 compile-gate.sh 없음'
else
  stop_json "$TMP/v-none" false
  (PATH="$TMP/bin:$PATH" CLAUDE_PROJECT_DIR="$TMP/v-none" "$SH" "$ROOT/.claude/hooks/compile-gate.sh") <"$TMP/in" >"$TMP/out" 2>"$TMP/err"
  ACTUAL=$?
  check v 1 '없는 CLAUDE_PROJECT_DIR'
  err_has v '검사하지 못했습니다'
  out_empty v
fi

# x*: CLAUDE.md `## 명령어` 코드 블록의 넷째 줄(컴파일)을 읽어 돌린다.
# make_md <프로젝트> : stdin 을 코드 블록 내용으로 하는 CLAUDE.md 를 만든다.
make_md() {
  { printf '%s\n\n%s\n\n%s\n' '# 프로젝트' '## 명령어' '```'; cat; printf '%s\n' '```'; } >"$1/CLAUDE.md"
}

# xa: 컴파일 줄 성공 → 통과. 그 줄이 실행되고, gradlew 가 있어도 부르지 않는다.
d="$TMP/xa"
if new_proj "$d" && make_wrapper "$d/gradlew" 1 && make_md "$d" <<'EOF'
echo run >./run.called
echo build >./build.called
echo test >./test.called
echo 'COMPILE-OUT'; echo ok >./compile.called
EOF
then
  stop_json "$d" false
  run_same "$d"
  check xa 0 '컴파일 줄 rc 0 → 통과'
  out_empty xa
  err_empty xa
  called xa "$d/compile.called" '컴파일 줄'
  not_called xa "$d/gradlew.called" gradlew
  not_called xa "$d/run.called" '실행 줄'
  not_called xa "$d/build.called" '빌드 줄'
  not_called xa "$d/test.called" '테스트 줄'
else
  ng 'xa 시험 준비 실패'
fi

# xb: 컴파일 줄 실패 → 차단, 그 커맨드의 출력이 reason 에. gradlew 는 부르지 않는다.
d="$TMP/xb"
if new_proj "$d" && make_wrapper "$d/gradlew" 0 && make_md "$d" <<'EOF'
echo run
echo build
echo test
echo 'CL-OUT: Bar.java:9: error'; echo 'CL-ERR: FAILED' >&2; exit 3
EOF
then
  stop_json "$d" false
  run_same "$d"
  blocked xb '컴파일 줄 rc 3 → 차단'
  reason_has xb 'CL-OUT: Bar.java:9: error'
  reason_has xb 'CL-ERR: FAILED'
  reason_has xb '종료 코드 3'
  not_called xb "$d/gradlew.called" gradlew
else
  ng 'xb 시험 준비 실패'
fi

# xc: 줄 끝 주석이 붙어도 실행된다(주석은 셸이 버린다)
d="$TMP/xc"
if new_proj "$d" && make_wrapper "$d/gradlew" 1 && make_md "$d" <<'EOF'
echo run
echo build  # 테스트 미실행
echo test
echo ok >./compile.called  # 테스트 미실행
EOF
then
  stop_json "$d" false
  run_same "$d"
  check xc 0 '줄 끝 주석 → 통과'
  out_empty xc
  called xc "$d/compile.called" '컴파일 줄'
  args_are xc "$d/compile.called" 'ok'
  not_called xc "$d/gradlew.called" gradlew
else
  ng 'xc 시험 준비 실패'
fi

# xd, xe: wrapper 가 없고 컴파일 줄만 있는 프로젝트 → 그 줄로 검사한다
d="$TMP/xd"
if new_proj "$d" && make_md "$d" <<'EOF'
echo run
echo build
echo test
echo 'CL-OUT: no wrapper'; exit 1
EOF
then
  stop_json "$d" false
  run_same "$d"
  blocked xd 'wrapper 없음 + 컴파일 줄 rc 1 → 차단'
  reason_has xd 'CL-OUT: no wrapper'
else
  ng 'xd 시험 준비 실패'
fi
d="$TMP/xe"
if new_proj "$d" && make_md "$d" <<'EOF'
echo run
echo build
echo test
echo ok >./compile.called
EOF
then
  stop_json "$d" false
  run_same "$d"
  check xe 0 'wrapper 없음 + 컴파일 줄 rc 0 → 통과'
  out_empty xe
  called xe "$d/compile.called" '컴파일 줄'
else
  ng 'xe 시험 준비 실패'
fi

# xf: 블록 안의 빈 줄·공백뿐인 줄은 세지 않고, 줄 앞뒤 공백(탭 포함)은 뗀다
d="$TMP/xf"
if new_proj "$d" && make_wrapper "$d/gradlew" 1 \
  && printf '%s\n' 'echo run' '' '  echo build' '   ' 'echo test' "$(printf ' \t')echo ok >./compile.called$(printf ' \t') " | make_md "$d"
then
  stop_json "$d" false
  run_same "$d"
  check xf 0 '빈 줄·들여쓰기가 섞인 4줄 → 통과'
  called xf "$d/compile.called" '컴파일 줄'
  not_called xf "$d/gradlew.called" gradlew
else
  ng 'xf 시험 준비 실패'
fi

# xg: 컴파일 줄도 CLAUDE_PROJECT_DIR 의 CLAUDE.md 를 읽어 그 디렉터리에서 돌린다
d="$TMP/xg"
if new_proj "$d" && mkdir "$TMP/xg-proc" && make_md "$d" <<'EOF' && make_md "$TMP/xg-proc" <<'EOF2'
echo run
echo build
echo test
echo root >./compile.called
EOF
echo run
echo build
echo test
echo proc >./compile.called
EOF2
then
  stop_json "$TMP/xg-proc" false
  run_hook "$d" "$TMP/xg-proc"
  check xg 0 'CLAUDE_PROJECT_DIR 에서 컴파일 줄 실행'
  args_are xg "$d/compile.called" 'root'
  not_called xg "$TMP/xg-proc/compile.called" '프로세스 작업 디렉터리의 컴파일 줄'
else
  ng 'xg 시험 준비 실패'
fi

# xh: 줄 끝이 CRLF 인 CLAUDE.md, 마지막 줄 뒤에 개행이 없어도 읽는다
d="$TMP/xh"
if new_proj "$d" && make_wrapper "$d/gradlew" 1 \
  && printf '## 명령어\r\n```\r\necho run\r\necho build\r\necho test\r\necho ok >./compile.called\r\n```' >"$d/CLAUDE.md"; then
  stop_json "$d" false
  run_same "$d"
  check xh 0 'CRLF + 끝 개행 없음 → 통과'
  args_are xh "$d/compile.called" 'ok'
  not_called xh "$d/gradlew.called" gradlew
else
  ng 'xh 시험 준비 실패'
fi

# y*: 컴파일 줄을 쓸 수 없으면 고정 동작(gradlew → mvnw → 없으면 통과)을 쓴다.
# case_fixed <이름> <설명> [nomd|warn] : stdin 을 CLAUDE.md 전체로 쓴다(nomd 면 CLAUDE.md 를 만들지 않는다).
#   warn 은 `## 명령어` 절이 있는 fixture 다. wrapper 도 없으면 말없이 통과하지 않고 경고 후 통과(exit 1)한다.
#   fixture 에서 잘못 읽으면 실행될 줄은 ./compile.called 를 남긴다.
case_fixed() {
  cat >"$TMP/md"
  for w in gradlew mvnw none; do
    d="$TMP/$1-$w"
    new_proj "$d" || { ng "$1-$w 시험 준비 실패"; continue; }
    if [ "$3" != nomd ]; then cp "$TMP/md" "$d/CLAUDE.md" || { ng "$1-$w 시험 준비 실패"; continue; }; fi
    if [ "$w" != none ]; then make_wrapper "$d/$w" 1 || { ng "$1-$w 시험 준비 실패"; continue; }; fi
    stop_json "$d" false
    run_same "$d"
    if [ "$w" != none ]; then
      blocked "$1-$w" "$2 + $w rc 1 → 차단"
      reason_has "$1-$w" 'FAKE-ERR: BUILD FAILED'
      called "$1-$w" "$d/$w.called" "$w"
    elif [ "$3" = warn ]; then
      check "$1-$w" 1 "$2 + wrapper 없음 → 경고 후 통과"
      out_empty "$1-$w"
      err_has "$1-$w" '컴파일 줄을 읽지 못했고 gradlew·mvnw 도 없어 컴파일을 검사하지 못했습니다'
    else
      check "$1-$w" 0 "$2 + wrapper 없음 → 통과"
      out_empty "$1-$w"
      err_empty "$1-$w"
    fi
    not_called "$1-$w" "$d/compile.called" '컴파일 줄'
  done
}
case_fixed ya 'CLAUDE.md 없음' nomd </dev/null
case_fixed yb '`## 명령어` 절 없음' <<'EOF'
# 프로젝트

## 기술 스택

```
echo run
echo build
echo test
echo ok >./compile.called
```
EOF
case_fixed yc '제목이 `### 명령어`' <<'EOF'
### 명령어

```
echo run
echo build
echo test
echo ok >./compile.called
```
EOF
case_fixed yd '코드 블록 없음' warn <<'EOF'
## 명령어

echo run
echo build
echo test
echo ok >./compile.called
EOF
case_fixed ye '코드 블록이 다음 절에 있음' warn <<'EOF'
## 명령어

커맨드는 아래 절에 있다.

## 그 밖

```
echo run
echo build
echo test
echo ok >./compile.called
```
EOF
case_fixed yf '코드 블록이 닫히지 않음' warn <<'EOF'
## 명령어

```
echo run
echo build
echo test
echo ok >./compile.called
EOF
case_fixed yg '블록 3줄' warn <<'EOF'
## 명령어

```
echo run
echo build
echo ok >./compile.called
```
EOF
case_fixed yh '블록 5줄' warn <<'EOF'
## 명령어

```
echo run
echo build
echo test
echo ok >./compile.called
echo ok >./compile.called
```
EOF
case_fixed yi 'placeholder' warn <<'EOF'
## 명령어

```
{실행}      # 예: ./gradlew bootRun   |  ./mvnw spring-boot:run
{빌드}      # 예: ./gradlew build     |  ./mvnw verify
{테스트}    # 예: ./gradlew test      |  ./mvnw test
{컴파일}    # 예: echo ok >./compile.called
```
EOF
case_fixed yj '`#` 로 시작' warn <<'EOF'
## 명령어

```
echo run
echo build
echo test
# echo ok >./compile.called
```
EOF
printf '%s\n' '## 명령어' '' '```' 'echo run' 'echo build' 'echo test' '   ' '```' >"$TMP/yk.md"
case_fixed yk '넷째 줄이 공백뿐' warn <"$TMP/yk.md"
case_fixed ym '첫 코드 블록은 비고 둘째 블록이 4줄' warn <<'EOF'
## 명령어

```
```

```
echo run
echo build
echo test
echo ok >./compile.called
```
EOF

# z*: 커맨드 데이터 파일 `.claude/harness.json`. 파일이 있으면 그 파일만 쓴다.
# hj_proj <이름> : stdin 을 .claude/harness.json 으로 하는 프로젝트를 만든다($d 에 경로를 둔다).
#   gradlew(rc 1)와, 넷째 줄이 ./md.called 를 남기는 CLAUDE.md 를 함께 둔다. 파일을 쓰는 판이면 둘 다 불리지 않는다.
#   fixture 의 commands.compile 은 ./hj.called 를 남긴다.
hj_proj() {
  d="$TMP/$1"
  new_proj "$d" && make_wrapper "$d/gradlew" 1 && make_md "$d" <<'EOF' && cat >"$d/.claude/harness.json"
echo run
echo build
echo test
echo md >./md.called
EOF
}
hj_others_not_called() {
  not_called "$1" "$d/md.called" 'CLAUDE.md 컴파일 줄'
  not_called "$1" "$d/gradlew.called" gradlew
}
err_one_line() {
  n=$(grep -c '' "$TMP/err")
  if [ "$n" = 1 ]; then ok "$1-stderr 한 줄"; else ng "$1-stderr 기대 1줄 실제 ${n}줄"; fi
}

# za: 파일 정상 + 성공 → 통과, 출력 없음. 모르는 키는 무시한다.
if hj_proj za <<'EOF'
{
  "commands": {
    "run": "echo run >./run.called",
    "build": "echo build >./build.called",
    "test": "echo test >./test.called",
    "check": "echo check >./check.called",
    "compile": "echo 'HJ-OUT'; echo ok >./hj.called"
  },
  "build_status": "no-tests",
  "compile_status": "verified",
  "other": [1, 2]
}
EOF
then
  stop_json "$d" false
  run_same "$d"
  check za 0 'harness.json 컴파일 rc 0 → 통과'
  out_empty za
  err_empty za
  called za "$d/hj.called" 'commands.compile'
  args_are za "$d/hj.called" 'ok'
  hj_others_not_called za
  not_called za "$d/run.called" 'commands.run'
  not_called za "$d/build.called" 'commands.build'
  not_called za "$d/test.called" 'commands.test'
  not_called za "$d/check.called" 'commands.check'
else
  ng 'za 시험 준비 실패'
fi

# zb: 파일 정상 + 실패 → 차단, 그 커맨드의 출력과 종료 코드가 reason 에
if hj_proj zb <<'EOF'
{"commands": {"compile": "echo 'HJ-OUT: Baz.java:5: error'; echo 'HJ-ERR: FAILED' >&2; echo ok >./hj.called; exit 3"}, "compile_status": "verified"}
EOF
then
  stop_json "$d" false
  run_same "$d"
  blocked zb 'harness.json 컴파일 rc 3 → 차단'
  reason_has zb 'HJ-OUT: Baz.java:5: error'
  reason_has zb 'HJ-ERR: FAILED'
  reason_has zb '종료 코드 3'
  called zb "$d/hj.called" 'commands.compile'
  hj_others_not_called zb
else
  ng 'zb 시험 준비 실패'
fi

# zc: compile_status 가 unverified → 컴파일을 돌리지 않고 경고 후 통과
if hj_proj zc <<'EOF'
{"commands": {"compile": "echo ok >./hj.called"}, "compile_status": "unverified"}
EOF
then
  stop_json "$d" false
  run_same "$d"
  check zc 1 'compile_status unverified → 경고 후 통과'
  err_has zc '.claude/harness.json 의 compile_status 가 unverified 라 컴파일을 검사하지 않았습니다'
  err_one_line zc
  out_empty zc
  not_called zc "$d/hj.called" 'commands.compile'
  hj_others_not_called zc
else
  ng 'zc 시험 준비 실패'
fi

# zd~zo: 쓸 수 없는 파일 → 경고 후 통과(exit 1). 아무것도 실행하지 않는다(CLAUDE.md 줄·gradlew 로 넘어가지 않는다).
# case_hj_bad <이름> <설명> <경고에 있어야 할 문구> : stdin 을 .claude/harness.json 으로 쓴다.
case_hj_bad() {
  hj_proj "$1" || { ng "$1 시험 준비 실패"; return; }
  stop_json "$d" false
  run_same "$d"
  check "$1" 1 "$2 → 경고 후 통과"
  err_has "$1" '.claude/harness.json'
  err_has "$1" "$3"
  err_has "$1" '검사하지 못했습니다'
  err_one_line "$1"
  out_empty "$1"
  not_called "$1" "$d/hj.called" 'commands.compile'
  hj_others_not_called "$1"
}
case_hj_bad zd '깨진 JSON' 'JSON 값 하나로 읽지 못해' <<'EOF'
{"commands": {"compile": "echo ok >./hj.called"
EOF
case_hj_bad ze '최상위가 배열' '최상위가 객체가 아니라' <<'EOF'
[{"commands": {"compile": "echo ok >./hj.called"}}]
EOF
case_hj_bad zf 'commands.compile 없음' 'commands.compile' <<'EOF'
{"commands": {"build": "echo ok >./hj.called"}, "compile_status": "verified"}
EOF
case_hj_bad zg 'commands 없음' 'commands.compile' <<'EOF'
{"compile": "echo ok >./hj.called"}
EOF
case_hj_bad zh 'commands.compile 이 숫자' 'commands.compile' <<'EOF'
{"commands": {"compile": 1}}
EOF
case_hj_bad zi 'commands.compile 이 공백뿐' 'commands.compile' <<'EOF'
{"commands": {"compile": " \t\n "}}
EOF
case_hj_bad zj 'compile_status 가 모르는 값' 'compile_status' <<'EOF'
{"commands": {"compile": "echo ok >./hj.called"}, "compile_status": "no-tests"}
EOF
case_hj_bad zk 'compile_status 가 null' 'compile_status' <<'EOF'
{"commands": {"compile": "echo ok >./hj.called"}, "compile_status": null}
EOF
case_hj_bad zl 'commands 가 문자열' 'commands.compile' <<'EOF'
{"commands": "echo ok >./hj.called"}
EOF
# zm, zn: jq 가 값 하나를 읽은 뒤 실패하거나 값을 더 읽는 파일
case_hj_bad zm '객체 뒤가 잘린 파일' 'JSON 값 하나로 읽지 못해' <<'EOF'
{"commands": {"compile": "echo ok >./hj.called"}}{
EOF
case_hj_bad zn '객체 두 개' 'JSON 값 하나로 읽지 못해' <<'EOF'
{"commands": {"compile": "echo ok >./hj.called"}}
{"commands": {"compile": "echo ok >./hj.called"}}
EOF
case_hj_bad zo '빈 파일' 'JSON 값 하나로 읽지 못해' </dev/null
# zt~zv: commands.compile 값에 줄바꿈(LF·CR)이 있으면 쓰지 않는다. 커맨드는 한 줄이다.
# zv 는 표식 쓰기 뒤에 `;` 를 둔다(없으면 표식 파일 이름 끝에 CR 이 붙어 호출 흔적을 못 본다).
case_hj_bad zt 'commands.compile 가운데 LF' '줄바꿈' <<'EOF'
{"commands": {"compile": "echo ok >./hj.called\necho two"}}
EOF
case_hj_bad zu 'commands.compile 끝 LF' '줄바꿈' <<'EOF'
{"commands": {"compile": "echo ok >./hj.called\n"}}
EOF
case_hj_bad zv 'commands.compile 끝 CRLF' '줄바꿈' <<'EOF'
{"commands": {"compile": "echo ok >./hj.called; true\r\n"}}
EOF

# zp: compile_status 키가 없으면 verified 로 본다
if hj_proj zp <<'EOF'
{"commands": {"compile": "echo ok >./hj.called"}}
EOF
then
  stop_json "$d" false
  run_same "$d"
  check zp 0 'compile_status 없음 → 실행, 통과'
  out_empty zp
  err_empty zp
  called zp "$d/hj.called" 'commands.compile'
  hj_others_not_called zp
else
  ng 'zp 시험 준비 실패'
fi

# zq: 큰따옴표·작은따옴표·`$`·공백이 든 커맨드도 그대로 sh -c 에 넘긴다
if jq -n --arg c 'X=env; printf '\''%s|%s|%s|%s'\'' "a  b" '\''$X'\'' "$X" "$((1+2))" >./hj.called' '{commands: {compile: $c}}' >"$TMP/zq.json" && hj_proj zq <"$TMP/zq.json"; then
  stop_json "$d" false
  run_same "$d"
  check zq 0 '따옴표·$·공백이 든 커맨드 → 통과'
  out_empty zq
  err_empty zq
  args_are zq "$d/hj.called" 'a  b|$X|env|3'
  hj_others_not_called zq
else
  ng 'zq 시험 준비 실패'
fi

# zr: CLAUDE_PROJECT_DIR 의 파일을 읽어 그 디렉터리에서 돌린다. 프로세스 작업 디렉터리의 파일은 읽지 않는다.
if hj_proj zr-proc <<'EOF' && hj_proj zr <<'EOF2'
{"commands": {"compile": "echo proc >./hj.called"}}
EOF
{"commands": {"compile": "echo root >./hj.called"}}
EOF2
then
  stop_json "$TMP/zr-proc" false
  run_hook "$d" "$TMP/zr-proc"
  check zr 0 'CLAUDE_PROJECT_DIR 의 harness.json 으로 컴파일'
  args_are zr "$d/hj.called" 'root'
  not_called zr "$TMP/zr-proc/hj.called" '프로세스 작업 디렉터리의 commands.compile'
  hj_others_not_called zr
else
  ng 'zr 시험 준비 실패'
fi

# zs: CLAUDE.md·wrapper 없이 파일만 있는 프로젝트 → 그 커맨드로 검사한다
d="$TMP/zs"
if new_proj "$d" && printf '%s\n' '{"commands": {"compile": "echo HJ-OUT: only; exit 1"}}' >"$d/.claude/harness.json"; then
  stop_json "$d" false
  run_same "$d"
  blocked zs '파일만 있음 + rc 1 → 차단'
  reason_has zs 'HJ-OUT: only'
else
  ng 'zs 시험 준비 실패'
fi

echo "통과 $PASS / 실패 $FAIL"
[ "$FAIL" -eq 0 ]
