#!/bin/sh
# PreToolUse(Bash) 훅: stdin JSON 의 tool_input.command 를 검사한다. exit 2 = 차단, exit 1 = 검사 못함(경고 후 통과).
# 두 단계다. 명령 문자열 전체에 정규식을 먼저 대고, 맞으면 바로 차단한다.
# 정규식이 통과시킨 명령만 판정기 guard_judge.py 에 넘긴다. 판정기는 더 막기만 한다.
# 판정기가 실패하면 정규식 검사만 한 것으로 두고 경고 후 통과시킨다(exit 1).
if ! command -v jq >/dev/null 2>&1; then
  echo 'guard-bash: jq 가 없어 명령을 검사하지 못했습니다(통과).' >&2
  exit 1
fi
# 명령 치환은 끝의 줄바꿈을 지운다. 명령 끝의 줄바꿈을 지키려고 끝에 x 를 붙였다 떼고, jq 가 붙인 줄바꿈 하나만 뗀다.
if ! cmd=$(jq -er '.tool_input.command | select(type == "string")' 2>/dev/null; rc=$?; printf x; exit "$rc"); then
  echo 'guard-bash: 입력을 읽지 못해 명령을 검사하지 못했습니다(통과).' >&2
  exit 1
fi
cmd=${cmd%x}
cmd=${cmd%?}

# 판정기 실패. 인자: 원인
judge_failed() {
  echo "guard-bash: 판정기 $1. 정규식 검사만 했고 판정기로는 명령을 검사하지 못했습니다(통과)." >&2
  exit 1
}

printf '%s\n' "$cmd" | grep -qE 'rm\s+-rf|git\s+push\s+--force|git\s+reset\s+--hard|[Dd][Rr][Oo][Pp]\s+[Tt][Aa][Bb][Ll][Ee]'
case $? in
  0)
    echo 'BLOCKED: 위험한 명령어가 감지되었습니다.' >&2
    exit 2
    ;;
  1)
    dir=$(dirname -- "$0") && [ -n "$dir" ] || judge_failed '실행 실패(판정기 경로를 찾지 못함)'
    here=$(CDPATH= cd -- "$dir" && pwd) && [ -n "$here" ] || judge_failed '실행 실패(판정기 경로를 찾지 못함)'
    # 명령 치환은 끝의 줄바꿈을 지운다. 출력을 글자 그대로 보려고 끝에 x 를 붙였다 뗀다.
    jout=$(printf '%s' "$cmd" | python3 "$here/guard_judge.py" 2>/dev/null; jrc=$?; printf x; exit "$jrc")
    jrc=$?
    jout=${jout%x}
    case $jrc in
      0) ;;
      3) judge_failed '해석 실패(닫히지 않은 따옴표 등)' ;;
      4) judge_failed '시간 초과' ;;
      *) judge_failed "실행 실패(python3 가 없거나 판정기가 rc $jrc 로 끝남)" ;;
    esac
    # 출력 형식: 끝 줄은 정확히 OK, 그 앞 줄은 모두 BLOCK<TAB>이유(이유는 한 글자 이상). 하나라도 어긋나면 받지 않는다.
    nl='
'
    tab=$(printf '\t')
    case $jout in
      "OK$nl") rest= ;;
      *"${nl}OK$nl") rest=${jout%"OK$nl"} ;;
      *) judge_failed '출력 형식 오류' ;;
    esac
    blocked=0
    reasons=
    while [ -n "$rest" ]; do
      line=${rest%%"$nl"*}
      rest=${rest#*"$nl"}
      case $line in
        "BLOCK$tab"?*) blocked=1; reasons="$reasons${reasons:+, }${line#"BLOCK$tab"}" ;;
        *) judge_failed '출력 형식 오류' ;;
      esac
    done
    if [ "$blocked" = 1 ]; then
      echo "BLOCKED: 위험한 명령어가 감지되었습니다. ($reasons)" >&2
      exit 2
    fi
    exit 0
    ;;
  *)
    echo 'guard-bash: grep 실행에 실패해 명령을 검사하지 못했습니다(통과).' >&2
    exit 1
    ;;
esac
