#!/bin/sh
# Stop 훅: 프로젝트 루트에서 컴파일을 돌린다. 실패하면 stdout 에 {"decision":"block","reason":…} 을 내고 exit 0(차단).
# exit 1 = 검사 못함(경고 후 통과). stdout 에는 그 JSON 말고 아무것도 쓰지 않는다.
# 환경 변수 HARNESS_COMPILE_GATE 가 정확히 off 면 아무것도 하지 않고 무출력 exit 0(README 「컴파일 검증 hook」).
if [ "${HARNESS_COMPILE_GATE-}" = off ]; then
  exit 0
fi
if ! command -v jq >/dev/null 2>&1; then
  echo 'compile-gate: jq 가 없어 컴파일을 검사하지 못했습니다(통과).' >&2
  exit 1
fi
# stop_hook_active 가 true 면 이미 Stop 훅의 차단으로 이어진 응답이다. 다시 막으면 재개가 반복되므로 통과시킨다.
# jq 가 값을 낸 뒤 실패하는 입력(잘린 JSON 등)도 읽기 실패로 본다.
if ! active=$(jq -r '.stop_hook_active | select(type == "boolean")' 2>/dev/null); then
  active=
fi
case $active in
  true)
    exit 0
    ;;
  false)
    ;;
  *)
    echo 'compile-gate: 입력을 읽지 못해 컴파일을 검사하지 못했습니다(통과).' >&2
    exit 1
    ;;
esac
if ! cd -- "$CLAUDE_PROJECT_DIR"; then
  echo 'compile-gate: 프로젝트 루트로 이동하지 못해 컴파일을 검사하지 못했습니다(통과).' >&2
  exit 1
fi
compile_cmd=
# 커맨드 데이터 파일 `.claude/harness.json` 이 있으면 그 파일의 commands.compile 만 쓴다. 쓸 수 없는 파일이어도
# 고정 커맨드로 넘어가지 않는다(설정 오류가 가려지지 않게 경고 후 통과).
# compile_status 키가 없으면 verified 로 본다. 값이 하나가 아닌 파일(빈 파일, 값 뒤가 잘린 파일)은 읽기 실패로 본다.
# 공백뿐인지는 jq 정규식 없이 본다(공백·탭·LF·CR).
# 커맨드는 한 줄이다. 공백뿐이 아닌 값에 줄바꿈(LF·CR)이 있으면 쓰지 않는다.
# 앞의 공백·탭을 건너뛴 첫 글자가 # 이면 커맨드 없이 주석뿐이다. 돌리지 않는다.
if [ -e ./.claude/harness.json ]; then
  if ! kind=$(jq -rs '
    if length != 1 then "unreadable"
    else .[0]
      | if type != "object" then "notobject"
        else (.commands | if type == "object" then .compile else null end) as $c
          | if ($c | type) != "string" or ($c | explode | all(.[]; . == 32 or . == 9 or . == 10 or . == 13)) then "nocompile"
            elif ($c | explode | any(.[]; . == 10 or . == 13)) then "newline"
            elif ($c | explode | map(select(. != 32 and . != 9)) | .[0]) == 35 then "comment"
            elif has("compile_status") | not then "run:" + $c
            elif .compile_status == "verified" then "run:" + $c
            elif .compile_status == "unverified" then "unverified"
            else "badstatus"
            end
        end
    end' ./.claude/harness.json 2>/dev/null); then
    kind=unreadable
  fi
  case $kind in
    run:*)
      compile_cmd=${kind#run:}
      ;;
    unverified)
      echo 'compile-gate: .claude/harness.json 의 compile_status 가 unverified 라 컴파일을 검사하지 않았습니다(통과).' >&2
      exit 1
      ;;
    notobject)
      echo 'compile-gate: .claude/harness.json 의 최상위가 객체가 아니라 컴파일을 검사하지 못했습니다(통과).' >&2
      exit 1
      ;;
    nocompile)
      echo 'compile-gate: .claude/harness.json 의 commands.compile 이 없거나 문자열이 아니거나 공백뿐이라 컴파일을 검사하지 못했습니다(통과).' >&2
      exit 1
      ;;
    newline)
      echo 'compile-gate: .claude/harness.json 의 commands.compile 에 줄바꿈이 있어 컴파일을 검사하지 못했습니다(통과).' >&2
      exit 1
      ;;
    comment)
      echo 'compile-gate: .claude/harness.json 의 commands.compile 이 커맨드 없이 주석만 있어 컴파일을 검사하지 못했습니다(통과).' >&2
      exit 1
      ;;
    badstatus)
      echo 'compile-gate: .claude/harness.json 의 compile_status 가 verified·unverified 가 아니라 컴파일을 검사하지 못했습니다(통과).' >&2
      exit 1
      ;;
    *)
      echo 'compile-gate: .claude/harness.json 을 JSON 값 하나로 읽지 못해 컴파일을 검사하지 못했습니다(통과).' >&2
      exit 1
      ;;
  esac
fi
if [ -n "$compile_cmd" ]; then
  out=$(sh -c "$compile_cmd" 2>&1)
elif [ -f ./gradlew ]; then
  out=$(sh ./gradlew -q compileJava compileTestJava 2>&1)
elif [ -f ./mvnw ]; then
  out=$(sh ./mvnw -q test-compile 2>&1)
else
  echo 'compile-gate: .claude/harness.json 이 없고 gradlew·mvnw 도 없어 컴파일을 검사하지 못했습니다(통과).' >&2
  exit 1
fi
rc=$?
if [ "$rc" -eq 0 ]; then
  exit 0
fi
# 컴파일 출력은 exit 2 + stderr 로 보내지 않는다. 그 경로는 stderr 에 「파일 없음」 문구가 있으면 차단되지 않는다.
# 마지막 명령이므로 jq 가 실패하면 그 종료 코드와 오류문이 그대로 나간다.
printf '%s\n' "$out" | tail -n 200 |
  jq -Rsc --arg head "compile-gate: 컴파일 실패(종료 코드 $rc). 출력의 끝 200줄:" '{decision: "block", reason: ($head + "\n" + rtrimstr("\n"))}'
