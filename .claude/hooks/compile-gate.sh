#!/bin/sh
# Stop 훅: 프로젝트 루트에서 컴파일을 돌린다. 실패하면 stdout 에 {"decision":"block","reason":…} 을 내고 exit 0(차단).
# exit 1 = 검사 못함(경고 후 통과). stdout 에는 그 JSON 말고 아무것도 쓰지 않는다.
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
# CLAUDE.md `## 명령어` 절의 첫 코드 블록이 4줄(실행·빌드·테스트·컴파일)이면 넷째 줄을 컴파일 커맨드로 쓴다.
# 읽는 규칙은 scripts/execute.py 의 _load_build_command 와 같다: 절 제목은 줄 전체가 같아야 하고, 다음 `## ` 줄에서 멈추며,
# 블록 안의 빈 줄은 세지 않고 줄 앞뒤 공백은 뗀다. 블록이 닫히지 않았거나 4줄이 아니거나, 넷째 줄이 `#`(주석만)이나
# `{`(placeholder)로 시작하면 쓰지 않고 아래의 고정 커맨드로 간다.
# state: 0 = 절 찾는 중, 1 = 절 안, 2 = 블록 안, 3 = 블록 닫힘
compile_cmd=
state=0
if [ -f ./CLAUDE.md ]; then
  cr=$(printf '\r')
  n=0
  fourth=
  while IFS= read -r line || [ -n "$line" ]; do
    line=${line%"$cr"}
    if [ "$state" -eq 0 ]; then
      if [ "$line" = '## 명령어' ]; then
        state=1
      fi
      continue
    fi
    case $line in
      '```'*)
        if [ "$state" -eq 2 ]; then
          state=3
          break
        fi
        state=2
        ;;
      '## '*)
        break
        ;;
      *)
        if [ "$state" -eq 2 ]; then
          line=${line#"${line%%[![:space:]]*}"}
          line=${line%"${line##*[![:space:]]}"}
          if [ -n "$line" ]; then
            n=$((n + 1))
            if [ "$n" -eq 4 ]; then
              fourth=$line
            fi
          fi
        fi
        ;;
    esac
  done <./CLAUDE.md
  if [ "$state" -eq 3 ] && [ "$n" -eq 4 ]; then
    case $fourth in
      '#'* | '{'*)
        ;;
      *)
        compile_cmd=$fourth
        ;;
    esac
  fi
fi
# 컴파일 줄은 줄 전체를 셸에 넘긴다(뒤 주석은 셸이 버린다).
if [ -n "$compile_cmd" ]; then
  out=$(sh -c "$compile_cmd" 2>&1)
elif [ -f ./gradlew ]; then
  out=$(sh ./gradlew -q compileJava compileTestJava 2>&1)
elif [ -f ./mvnw ]; then
  out=$(sh ./mvnw -q test-compile 2>&1)
elif [ "$state" -ge 1 ]; then
  # `## 명령어` 절은 있는데 컴파일 줄을 못 쓰고 wrapper 도 없다. 절이 없는 프로젝트는 아래에서 말없이 통과한다.
  echo 'compile-gate: CLAUDE.md `## 명령어`의 컴파일 줄을 읽지 못했고 gradlew·mvnw 도 없어 컴파일을 검사하지 못했습니다(통과).' >&2
  exit 1
else
  exit 0
fi
rc=$?
if [ "$rc" -eq 0 ]; then
  exit 0
fi
# 컴파일 출력은 exit 2 + stderr 로 보내지 않는다. 그 경로는 stderr 에 「파일 없음」 문구가 있으면 차단되지 않는다.
# 마지막 명령이므로 jq 가 실패하면 그 종료 코드와 오류문이 그대로 나간다.
printf '%s\n' "$out" | tail -n 200 |
  jq -Rsc --arg head "compile-gate: 컴파일 실패(종료 코드 $rc). 출력의 끝 200줄:" '{decision: "block", reason: ($head + "\n" + rtrimstr("\n"))}'
