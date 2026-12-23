# Harness Framework (Java · Spring)

Claude Code로 Java/Spring 프로젝트를 step 단위로 자동 개발하는 오케스트레이션 프레임워크.

작업을 여러 step으로 쪼개 `phases/`에 정의하면, `execute.py`가 각 step을 독립된 Claude 세션에
순차로 전달하고, 검증 실패 시 자동 재시도하며, 성공하면 커밋 후 다음 step으로 넘어간다.

## 동작 방식

1. `phases/{ticket}/step{N}.md`에 step을 정의한다
2. `execute.py`가 각 step을 Claude Code(`claude -p`)에 순차 전달한다
3. Claude가 코드를 작성하고 **`.claude/harness.json`의 `commands.build`에 적힌 빌드 커맨드**로 검증한다
4. Claude가 완료를 보고하면 `execute.py`가 같은 빌드 커맨드를 직접 다시 돌려 exit 0일 때만 완료로 확정한다. step 파일에 적힌 그 밖의 완료 기준(「보여야 하는 것」) 중 `- 테스트 통과:` 줄에 적힌 테스트만 `execute.py`가 빌드 뒤 테스트 리포트에서 대조하고, 나머지는 세션이 확인하며 `execute.py`는 다시 확인하지 않는다. `.claude/harness.json`에 `commands.check`를 적어 두면 그 커맨드도 빌드 뒤에 돌려 exit 0이어야 완료로 확정한다
5. 실패하면 이전 에러를 프롬프트에 피드백해 재시도한다. 시도는 첫 시도를 포함해 최대 3회다 (빌드 시간 초과·검사 명령 시간 초과·세션 시간 초과·변경 없는 실패는 재시도 없이 중단)
6. 성공하면 코드/메타데이터를 분리 커밋하고 다음 step으로 넘어간다. 끝내 실패하거나 blocked로 끝나면 `phases/` 상태 파일만 커밋하고, 빌드를 통과하지 않은 코드는 커밋하지 않고 작업 트리에 남긴다. phase 파일(`step{N}.md`·`index.json`)을 실행 전에 커밋해 두지 않았으면 실행기가 만드는 커밋 중 그 파일을 처음 담는 커밋(step 코드·산출물 기록·실패 기록·중단 기록·phase 완료)에 함께 들어간다.

세션이 커밋하거나 HEAD·브랜치를 바꾸면 `execute.py`는 그 step을 재시도 없이 멈춘다 (세션이 만든 커밋은 되돌리지 않는다).
성공한 step을 커밋하다 git 명령이 실패하면 `execute.py`는 다음 step으로 넘어가지 않고 exit 1로 멈춘다 (step은 `completed`로 남고 변경은 작업 트리에 남는다. 복구는 `/harness` 문서의 「에러 복구」).
세션이 정상 종료했고 `phases/` 밖 파일을 하나도 바꾸지 않은 채 실패를 적거나 상태를 적지 않고 끝나면 `execute.py`는 남은 시도가 있어도 재시도하지 않고 그 step을 error로 멈춘다 (세션이 완료를 적은 뒤의 빌드 실패와 세션의 exit code가 0이 아니거나 없는 경우는 기존대로 재시도한다).
세션이 테스트를 지우거나 끄는 등 판정 기준을 바꾼 변경은 막지 않고 step의 `criteria_warnings`와 화면에 경고로 남긴다.
step 시작 뒤 작업 트리에 생긴 변경 중 step 파일 「범위」에 없는 경로(`phases/` 아래 제외)도 막지 않고 step의 `scope_warnings`와 화면에 경고로 남긴다. 세션이 바꿨는지 빌드가 바꿨는지 가리지 않고, 「범위」 칸이 없는 옛 양식 step은 검사하지 않는다.
step 파일 「Acceptance Criteria」 칸의 `- 테스트 통과:` 줄에 적힌 테스트가 리포트 한 곳에서 실패로 확정되면 빌드가 통과했어도 완료로 확정하지 않고 빌드 실패와 같이 재시도한다. 리포트에서 찾지 못했거나 판정하지 못한 테스트(리포트에 없음·전부 건너뜀·여러 곳에서 찾음·읽지 못한 리포트가 있어 실패를 확정하지 않음)는 막지 않고 step의 `report_warnings`와 화면에 경고로 남기며, 완료·커밋은 그대로다. `- 테스트 통과:` 줄이 없는 step은 대조하지 않는다.
step 세션은 프로젝트 폴더 안의 파일 읽기·편집과 파일 명령, 일부 읽기 전용 명령, `./gradlew`·`./mvnw` 실행이 허용된 상태로 돈다. 승인이 필요한 그 밖의 호출은 묻지 않고 거부되며, 거부 내역은 step의 `permission_denials`와 화면에 남는다 (아래 「step 세션의 권한」).

빌드툴·Java/Spring 버전·영속성·아키텍처 패턴은 고정하지 않는다. 프로젝트마다 다르므로
`/bootstrap`이 기존 소스를 분석해 문서를 채운다.

## 사전 요구사항

- [Claude Code](https://claude.ai/code) CLI v2.1.259 이상 (`execute.py`가 쓰는 권한 옵션의 최소 버전)
- Python 3 (`execute.py` 실행, 위험 커맨드 차단 hook의 판정기 `guard_judge.py`. python3 가 없으면 차단 hook은 정규식 검사만 한다. 정규식에 맞는 명령은 그대로 막고, 정규식이 통과시킨 Bash 호출과 hook이 풀어 준 `grep` 한 줄 검색(「프레임워크 자체 테스트」 절)에는 경고를 낸 뒤 통과시킨다)
- jq (hook의 입력 읽기·차단 결과 출력용 — 위험 커맨드 차단, 컴파일 검증. 없으면 경고 후 검사 없이 통과)
- Java + Spring 프로젝트 (Gradle Wrapper 또는 Maven Wrapper 포함)

## 설치

프로젝트 루트에 파일을 복사한다. git 저장소의 맨 위 폴더가 프로젝트 루트여야 한다. 저장소 하위 폴더 설치는 지원하지 않는다.

```bash
git clone https://github.com/yeochul-jeon/harness_java_framework.git
cp -r harness_java_framework/.claude   my-project/
cp -r harness_java_framework/docs      my-project/
cp -r harness_java_framework/scripts   my-project/
cp    harness_java_framework/CLAUDE.md my-project/
```

복사한 파일에는 판 번호가 없다. 설치한 판은 `git -C harness_java_framework describe --tags`로 확인해 설치 커밋 메시지에 적어 둔다.

`execute.py`는 step마다 세션의 전체 응답을 `phases/{ticket}/step{N}-output.json`에 남긴다(마지막 시도의 것). 시도마다의 응답은 `step{N}-attempt{K}-output.json`에 따로 남고, 그 step을 다시 실행하면 첫 시도 전에 지워진다. 두 파일의 `usage` 키에는 그 시도의 사용량 요약(모델 이름, 턴 수, 소요 시간(ms), 입력·캐시 쓰기·캐시 읽기·출력 토큰, 비용, 세션 ID)이 들어가고, 화면에는 `사용량:` 한 줄(모델·턴 수·초 단위 시간·토큰·소수 둘째 자리 비용, 세션 ID 없음)이 찍힌다. 토큰 수는 세션 결과의 `usage` 값 그대로이고 비용은 `total_cost_usd`다. 결과를 읽지 못하면 `WARN` 한 줄과 `"usage": null`만 남는다. 세션 시간 초과와 인자를 모르는 옛 CLI에서는 읽지 않아 경고 없이 `"usage": null`이고 `사용량:` 줄도 없다. 어느 경우든 판정은 바뀌지 않는다. 세션이 브랜치를 바꿨으면 출력 파일을 쓰지 않는다. 사용량은 커밋되는 `index.json`에 넣지 않는다. 이 파일들은 커밋하지 않는다.
`git status`에 계속 보이지 않게 하려면 프로젝트의 `.gitignore`에 아래 줄을 넣는다.

```
phases/**/step*-output.json
```

`phases/`를 통째로 넣지 않는다. `execute.py`가 커밋할 때 `git add`가 무시된 `phases/`를 만나 실패한다 — 완료된 step과 phase 완료를 커밋할 때는 `ERROR:` 줄을 찍고 멈추고, 실패·중단된 step의 상태 커밋은 `WARN: 상태 커밋 실패(git add)`를 찍고 건너뛴다.

## 설정

프로젝트에서 Claude Code를 열고 **한 번만** 실행한다.

```
/bootstrap
```

`/bootstrap`이 기존 소스를 스캔해 빌드툴·Java/Spring 버전·영속성·패키지 구조·사내 프레임워크를
판별하고, `CLAUDE.md`와 `docs/`의 placeholder를 채우고 `.claude/harness.json`(커맨드 데이터 파일)을 만든 뒤 결과를 보고한다.
보고에는 준비도도 들어간다: 빌드 커맨드와 함께 돌아 위반이면 빌드를 실패시키는 검사 수단(정적 분석·구조 테스트·커버리지 하한)과
앱을 띄워 동작을 확인하는 skill이 각각 몇 개인지 세어 적고, 둘 다 0이면 자동 실행 전에 경고한다. 경고는 보고에만 적고 실행을 막지 않는다.
`/bootstrap`은 대화형 세션에서 실행한다. `claude -p`로 돌리면 `.claude/harness.json`을 쓰지 못하므로 보고에 나온 내용으로 직접 만들어야 한다.

빌드 커맨드는 **실제로 1회 실행해본다.** 성공하면 `.claude/harness.json`의 `build_status`를 `verified`로 적고(테스트가 돌지 않았으면 `no-tests`), 실패하거나 실행할 수 없으면 `unverified`로
적고 확인을 요청한다. `build_status`가 `unverified`면 `execute.py`가 step을 실행하지 않고 멈춘다.
빌드 커맨드가 틀리면 모든 step의 AC가 틀리기 때문이다.

`docs/PRD.md`는 코드에서 알 수 없으므로 직접 작성한다.
사내 공용 프레임워크를 쓰지 않으면 `docs/STACK_PROFILE.md`를 삭제한다.

## 사용

```
/harness
```

문서를 읽고 → 논의하고 → step으로 쪼갠 계획을 승인받아 → `phases/` 파일을 생성한다.
그다음 실행한다.

```bash
python3 scripts/execute.py ABC-1234          # 순차 실행
python3 scripts/execute.py ABC-1234 --push   # 완료 후 push
```

step 세션의 모델과 effort는 `execute.py`가 정하지 않는다. step 세션은 `execute.py`를 띄운 셸의 환경 변수를 물려받으므로, 고정하려면 함께 준다.

```bash
ANTHROPIC_MODEL=opus CLAUDE_CODE_EFFORT_LEVEL=high python3 scripts/execute.py ABC-1234
```

두 변수는 Claude Code 설정 파일의 `model`·`effortLevel`보다 앞선다. 주지 않으면 실행한 사람의 Claude Code 설정을 따르므로, 사람이나 날에 따라 다른 모델·effort로 돌 수 있다. 쓰인 모델 이름은 `step{N}-output.json`의 `usage`에 남지만 effort는 남지 않는다 — Claude Code 2.1.345에서 `CLAUDE_CODE_EFFORT_LEVEL=high`가 API 요청의 effort 값으로 실린 것을 세션 기록으로 확인했다.

`phases/` 밖에 커밋되지 않은 변경(미추적 파일 포함)이 있으면 `execute.py`는 목록을 보이고 멈춘다.
`/bootstrap`이 채운 문서를 포함해 그런 변경은 먼저 커밋한 뒤 실행한다.

변경 사항 리뷰는 `/review`.

phase가 끝난 뒤 `/harness`에서 교훈 정리를 지시하면, 세션이 상태 파일의 기록에서 다음 티켓에도 필요한 교훈 후보를 보이고 사용자가 고른 것만 `lessons/`에 파일로 쓴다.
쓴 파일은 사용자가 커밋한다. 다음 티켓의 `/harness`는 step을 설계할 때 그 step에 맞는 교훈만 골라 step 파일의 「읽어야 할 파일」에 넣는다.

## 구성

```
CLAUDE.md                     # 프로젝트 규칙 (커맨드는 적지 않는다 — .claude/harness.json에만 있다)
docs/
├── PRD.md                    # 무엇을 왜 만드는가
├── ARCHITECTURE.md           # 디렉토리 구조·패턴·데이터 흐름
├── ADR.md                    # 기술 선택과 트레이드오프
├── API_GUIDE.md              # URI·상태코드·에러 포맷·페이징 규약
├── GIT.md                    # 브랜치·커밋 규칙
└── STACK_PROFILE.md          # 사내/공용 프레임워크 설정 (선택 — 미사용 시 삭제)
.claude/
├── commands/{bootstrap,harness,review}.md
├── harness.json              # 커맨드 데이터 파일, 검증 커맨드의 단일 진실원 (틀에 들어 있지 않다. /bootstrap이 만든다)
└── settings.json             # Stop hook(컴파일 검증, hooks/compile-gate.sh) + 위험 커맨드 차단(hooks/guard-bash.sh + hooks/guard_judge.py)
scripts/
├── execute.py                # step 실행기
└── test_execute.py           # 실행기 테스트
lessons/                      # 티켓 간 교훈 (틀에 들어 있지 않다 — 첫 교훈을 쓸 때 프로젝트에서 생긴다)
.claude/skills/               # 앱 실행 절차 skill (틀에 들어 있지 않다 — 「앱 실행 확인」)
```

`docs/*.md`는 **매 step 프롬프트에 전부 주입된다.** 문서를 늘릴수록 토큰을 쓰고 신호가 희석되므로
필요한 것만 남긴다.
`lessons/`는 주입되지 않는다. `/harness`가 step마다 맞는 교훈만 「읽어야 할 파일」에 넣는다.

## step 세션의 권한

`execute.py`는 step 세션을 `--permission-mode acceptEdits --permission-prompts none`으로 띄운다.

- 허용: 프로젝트 폴더 안의 파일 읽기·편집, 프로젝트 폴더 안의 `mkdir`·`mv`·`rm` 같은 파일 명령, 읽기 전용 명령 일부(명령 꼴에 따라 거부될 수 있다 — 예: `python3 -I -m json.tool …`, `git -C <경로> diff`), `./gradlew …`, `./mvnw …`
- 거부: 프로젝트 폴더 밖 쓰기, `git commit`·`git tag` 같은 git 쓰기, `.claude/` 아래 쓰기, 그 밖에 승인이 필요한 모든 호출
- 거부돼도 세션은 이어진다. 거부 내역은 화면의 `⚠ 권한 거부 N건` 줄과 step의 `permission_denials`에 남는다.
  완료된 step에도 남을 수 있다 (세션이 곁다리로 쓴 `python3 -c …` 같은 명령). 완료 판정은 바꾸지 않는다.
- step에 다른 명령이 필요하면 `phases/{ticket}/index.json`에 `allowed_tools`를 넣는다. 기본 목록 뒤에 붙는다.
  ```json
  "allowed_tools": ["Bash(docker compose *)", "Bash(mvn *)"]
  ```
  빌드 커맨드가 wrapper가 아니면(`mvn`·`gradle`) 여기에 넣어야 세션이 빌드를 직접 돌릴 수 있다.
  세션이 이 필드를 고치면 `execute.py`가 세션 전 값으로 되돌리고 경고를 남긴다.

이 제한은 실수를 막는 장치이고 격리가 아니다.

- `./gradlew`·`./mvnw`를 허용하므로, 세션이 고친 빌드 스크립트가 임의 코드를 돌릴 수 있다.
- 프로젝트 폴더 안의 파일은 무엇이든 고치거나 지울 수 있다. `scripts/execute.py`와 다른 phase의 `index.json`(`allowed_tools` 포함)도 그 안에 있다.
  step 커밋의 변경 목록을 사람이 확인한다.
- 사용자 전역 설정·프로젝트 설정의 허용 규칙과 hook의 승인은 이 목록에 합쳐진다.
- 거부된 명령의 원문이 `permission_denials`에 남고 커밋된다. 명령에 비밀 값을 넣지 않는다.
- 격리가 필요하면 컨테이너·VM 안에서 실행한다.

## 앱 실행 확인

세션이 완료를 적은 뒤 `execute.py`가 다시 확인하는 것은 빌드 커맨드의 exit 0, `- 테스트 통과:` 줄의 리포트 대조, (있으면) `commands.check`다.
앱을 띄워 요청을 보내 본 결과는 `execute.py`가 다시 확인하지 않는다. 이유: 앱 실행은 환경에 따라 시간 초과·오판이 는다. 남기는 길은 둘이다.

**1. 앱을 띄우는 테스트** — `@SpringBootTest(webEnvironment = RANDOM_PORT)` 같은 테스트로 HTTP 동작을 확인하고,
step의 Acceptance Criteria에 `- 테스트 통과:` 줄로 적는다. `execute.py`가 테스트 리포트에서 대조한다. 권한을 더할 필요가 없다.
빌드 커맨드가 테스트를 돌리지 않으면(`build_status: no-tests`) 대조하지 않고, 리포트에서 찾지 못하면 경고로만 남는다.
리포트를 찾는 경로는 `/harness` D-3의 표기 규칙에 있다.

**2. 절차 skill** — 틀에는 들어 있지 않다. 대화형 세션에서 Claude Code의 `/run-skill-generator`를 실행하면
`.claude/skills/run-<프로젝트 이름>/` 아래에 이 프로젝트의 앱 실행 절차(`SKILL.md`)와 띄우고·요청을 보내고·끄는 스크립트가 생긴다.
이 명령은 앱을 실제로 띄워 보며 절차를 적는다. 생기는 파일의 이름과 꼴은 Gradle 샘플 1회에서 본 것이다(「검증한 범위」). 만든 파일은 커밋한다(`execute.py`는 커밋되지 않은 변경이 있으면 멈춘다).
`/bootstrap`은 만들지 않고, 그런 skill이 몇 개인지 세어 보고만 한다. 만든 skill에 띄우는 법·보내는 요청·기대 결과가 모두 적혀 있는지 확인한다.
셋이 모두 적혀 있고 step이 실행 중인 앱에서 보이는 동작을 바꾸면 `/harness`가 그 step 「검증 절차」에 추가 확인 항목을 넣는다.
세션은 본 결과를 `summary`에 적고, 하지 못했으면 `미확인: 앱 실행 확인 — 이유`를 적는다.
추가 확인은 완료 기준이 아니다. 앱 실행 결과로 완료를 판정하려면 step의 「보여야 하는 것」에 적는다.
그러면 세션이 직접 확인한 뒤에만 `completed`를 적고, 호출이 거부되거나 앱이 뜨지 않거나 응답이 없으면 step은 `blocked`로 멈춘다.
이 경우 추가 확인 항목은 넣지 않고, step에 skill 경로와 실제 호출 한 줄이 들어간다.

step 세션은 서버를 띄우고 `curl`을 보내고 끝내는 명령을 따로따로 승인받을 수 없다(「step 세션의 권한」).
step 세션에서 돌리려면 절차를 스크립트 하나에 담고, 그 호출 한 줄을 `allowed_tools`에 인자까지 그대로 적는다. `*`로 넓히지 않는다.
```json
"allowed_tools": ["Bash(sh .claude/skills/run-myapp/smoke.sh smoke)"]
```
위 경로와 인자는 예시다. `/run-skill-generator`가 만든 스크립트의 실제 이름과 호출 꼴을 그 skill의 `SKILL.md`에서 읽어 적는다.
스크립트가 응답의 기대값을 고정해 두었으면, 그 값을 바꾸는 step에서는 스크립트가 실패로 끝난다. 추가 확인이면 세션은 본 응답을 그대로 `summary`에 적는다. 앱 실행 결과를 「보여야 하는 것」에 적은 step이면 `completed`를 적지 못하고 `blocked`로 멈춘다. 스크립트는 `.claude/` 아래라 step 세션이 고칠 수 없다 — 사람이 고친다. 고치지 않으면 그 뒤의 실패가 새 문제인지 옛 기대값 때문인지 가릴 수 없다.
스크립트를 직접 쓰거나 만든 것을 점검할 때 볼 것:

- 빈 포트로 띄우고, 자기가 띄운 인스턴스에만 요청을 보낸다. 이미 떠 있는 서버의 응답을 성공으로 읽지 않는다.
- 기동 대기와 요청마다 시간 상한을 두고, 스크립트 전체에도 상한을 둔다. 세션 하나의 한도는 30분이고 그 안에 작업·빌드·이 스크립트가 다 들어간다.
  한도를 넘기면 그 step은 재시도 없이 error로 끝나고 세션이 적은 `summary`는 버려진다.
- 성공·실패·중단 어느 경우에도 자기가 띄운 프로세스만 끝낸다.
- 로그·응답 파일은 프로젝트 폴더 밖(임시 폴더)이나 git이 무시하는 경로(`build/` 등)에 둔다. 그 밖의 자리에 남으면 step 커밋에 섞이거나, 실패한 뒤 다음 실행이 멈춘다.
- 출력에 비밀 값을 넣지 않는다. `summary`는 커밋된다.

세션이 시간 초과로 끝나면 `execute.py`가 세션의 프로세스 그룹을 강제로 끝낸다. 이때 스크립트의 정리 코드는 돌지 않고,
그룹을 벗어난 프로세스는 남을 수 있다.

## 컴파일 검증 hook

Claude가 응답을 끝낼 때마다 프로젝트 루트에서 컴파일 커맨드를 돌린다.
실패하면 응답 종료를 한 번 막고 컴파일 오류 출력의 끝 200줄을 Claude에게 전달해 이어서 고치게 한다.

- 한 번 막은 뒤 이어진 응답은 다시 검사하지 않는다. 다음 입력 뒤에 다시 검사한다.
- 컴파일이 원래 깨져 있는 저장소에서는 응답마다 컴파일 1회와 추가 응답 1회가 더 든다.
  먼저 컴파일을 고치거나, 고칠 때까지 아래 「끄기」대로 끈다.
- 컴파일이 600초를 넘거나 jq가 없으면 검사 없이 통과한다.
- `.claude/harness.json`이 있으면 그 파일의 `commands.compile`을 돌린다. 이 값에 적힌 커맨드는 응답이 끝날 때마다 프로젝트 루트에서 그대로 실행된다.
  `compile_status`가 `unverified`면 커맨드 값 검사를 지난 뒤 컴파일을 돌리지 않고 검사하지 않았다는 경고를 내고 통과한다.
  파일이 깨졌으면 — JSON으로 읽을 수 없거나, `commands.compile`이 없거나 비었거나 줄바꿈이 들어 있거나 커맨드 없이 주석뿐이거나(앞의 공백·탭 뒤 `#`로 시작), `compile_status`가 모르는 값이면 — 경고를 내고 검사하지 않는다. 이때도 아래의 고정 커맨드로 넘어가지 않는다.
  주석뿐인 값은 돌리지 않고 `compile-gate: .claude/harness.json 의 commands.compile 이 커맨드 없이 주석만 있어 컴파일을 검사하지 못했습니다(통과).` 경고를 내고 통과한다. 커맨드 뒤에 주석이 붙은 값(`true # 설명`)은 그대로 돌린다.
- `.claude/harness.json`이 없으면 `gradlew`가 있을 때 `sh ./gradlew -q compileJava compileTestJava`, 없고 `mvnw`가 있을 때 `sh ./mvnw -q test-compile`을 돌린다.
  둘 다 없으면 `compile-gate: .claude/harness.json 이 없고 gradlew·mvnw 도 없어 컴파일을 검사하지 못했습니다(통과).` 경고를 내고 통과한다.
  `CLAUDE.md`에 적힌 커맨드는 읽지 않는다.
- 다른 빌드 도구를 쓰는 프로젝트는 `commands.compile`에 그 도구의 컴파일 커맨드를 적는다.
- 항상 프로젝트 루트에서 컴파일한다. 세션 중 worktree로 옮겨도 세션을 시작한 프로젝트 루트를 컴파일한다.
- `execute.py`가 띄우는 step 세션에서도 돈다.

### 끄기

환경 변수 `HARNESS_COMPILE_GATE`의 값이 정확히 `off`이면 이 hook은 컴파일하지 않고 아무것도 출력하지 않은 채 통과한다.
다른 값(`OFF`, `0`, `false`, 빈 값, 앞뒤에 공백이 붙은 `off` 등)이면 평소대로 검사한다. 위험 커맨드 차단 hook은 꺼지지 않는다.

- 이 프로젝트에서 나만 끄려면 `.claude/settings.local.json`에 적는다.
  ```json
  { "env": { "HARNESS_COMPILE_GATE": "off" } }
  ```
  이 파일을 손으로 만들었으면 프로젝트의 `.gitignore`(또는 `.git/info/exclude`)에 `.claude/settings.local.json`을 넣는다. Claude Code가 직접 만든 파일만 git에서 자동으로 빠진다(Claude Code 문서 기준).
  무시되지 않은 채 남으면 `execute.py`가 커밋되지 않은 변경으로 보고 시작하지 않는다.
- 한 번만 끄려면 `HARNESS_COMPILE_GATE=off claude`로 띄운다. 터미널에서 띄운 세션에서는 settings 파일의 `env` 값이 셸의 값보다 우선하므로, `settings.local.json`에 `off`를 둔 채로는 셸에서 다른 값을 줘도 켜지지 않는다.
- `.claude/settings.json`의 `env`에 넣으면 이 저장소를 쓰는 모두에게 꺼진다. 권하지 않는다.
- 세션 중에 값을 넣거나 바꾸면 파일을 저장할 때 반영되고, 키를 지우면 다음 세션부터 반영된다(Claude Code 문서 기준, 직접 확인하지 않음). 세션 중에 다시 켜려면 키를 지우지 말고 값을 `""`로 바꾼다. 확실한 적용은 새 세션이다.
- 끄면 `execute.py`의 step 세션에서도 꺼진다. step을 완료로 칠 때의 빌드(`commands.build`)는 `execute.py`가 세션 밖에서 돌리므로 그대로다. 잃는 것은 응답이 끝날 때마다 컴파일 오류를 Claude에게 돌려주는 것이다.

## 커맨드 데이터 파일

빌드·컴파일 커맨드는 프로젝트 루트의 `.claude/harness.json`에만 적는다. `execute.py`와 컴파일 검증 hook은 이 파일만 읽고, `CLAUDE.md`에서는 커맨드를 읽지 않는다. `/bootstrap`이 이 파일을 만든다.

```json
{
  "commands": {
    "run": "./gradlew bootRun",
    "build": "./gradlew build",
    "test": "./gradlew test",
    "compile": "./gradlew -q compileJava compileTestJava"
  },
  "build_status": "verified",
  "compile_status": "verified"
}
```

- `execute.py`는 `commands.build`와 `build_status`(`verified`·`unverified`·`no-tests`)를 읽는다.
- `commands.check`는 선택이고 위 예시에는 없다. `commands` 안에 `"check": "./gradlew checkstyleMain"`처럼 프로젝트에 실제로 있는 검사 커맨드를 적는다(이 예는 Checkstyle 플러그인을 건 프로젝트의 것이다). 있으면 `execute.py`가 세션이 완료를 적고 빌드가 통과하고 테스트 리포트 대조가 실패하지 않은 시도마다 이 커맨드를 프로젝트 루트에서 한 번 돌리고, exit 0이 아니면 그 step을 완료로 치지 않는다(빌드 실패와 같이 재시도. 30분을 넘기면 재시도 없이 error). 없으면 돌리지 않는다. 모든 step에 적용되고, step별로 끄는 방법은 없다. 컴파일 검증 hook은 이 키를 쓰지 않는다.
  이 커맨드가 파일을 바꾸면(포매터 등) 그 변경은 step 커밋에 들어가고, 바뀐 파일로 빌드를 다시 돌리지는 않는다. 파일을 바꾸지 않는 검사를 적는 쪽을 권한다.
  Gradle 프로젝트에서 이 커맨드가 `build/test-results/` 아래에 테스트 리포트를 쓰면, 같은 step의 다음 시도에서 테스트 리포트 대조가 그 파일도 읽는다. 같은 테스트의 통과 기록이 거기 있으면, 테스트 실패를 무시하게 설정한 빌드에서 실제 테스트 실패가 `여러 곳에서 찾음` 경고로 낮아지고(기본 설정에서는 빌드가 먼저 실패한다), 실패 기록만 남아 있으면 이후 시도가 계속 리포트 실패로 끝난다. 테스트를 돌리는 커맨드는 `commands.build`에 둔다.
- 컴파일 검증 hook은 `commands.compile`과 `compile_status`(`verified`·`unverified`)를 읽는다.
- 파일이 없으면 `execute.py`는 step을 시작하지 않고 아래 두 줄을 찍은 뒤 exit 1로 멈춘다. 새 브랜치도 만들지 않는다. 컴파일 검증 hook은 위 「컴파일 검증 hook」의 고정 커맨드를 돌린다.
  ```
    ERROR: .claude/harness.json 이 없다 — 빌드 커맨드를 읽을 수 없다.
    CLAUDE.md 의 `## 명령어` 블록은 더 읽지 않는다. /bootstrap 을 실행하거나 README 「커맨드 데이터 파일」 꼴로 직접 만들어 커밋하라.
  ```
- `/bootstrap`이 커맨드 넷과 상태 필드 둘을 적어 이 파일을 만든다. `commands.check`는 채우지 않고 후보만 보고한다. 파일이 이미 있으면 덮어쓰기 전에 확인을 구한다. 이전 판의 4줄 블록이 `CLAUDE.md`에 있는 프로젝트에서는 파일이 있는 것을 다시 읽어 확인한 뒤에만, 사용자 확인을 받아 `## 명령어` 절을 안내문으로 바꾼다. 파일을 쓰지 못했으면 블록을 그대로 둔다. 파일이 이미 있으면 블록이 아니라 파일의 값을 후보로 검증한다.
- `CLAUDE.md`의 `## 명령어` 절에는 커맨드를 적지 않는다. 그 절에는 안내문과 키 설명 두 줄, `@.claude/harness.json` import 한 줄이 있다. `execute.py`는 step 프롬프트의 `CLAUDE.md` 구획 뒤에 `## 커맨드 (.claude/harness.json)` 구획으로 이 파일의 원문을 한 번 싣는다. 커맨드를 고칠 때는 이 파일만 고친다.
- 커맨드를 손으로 고쳤으면 한 번 돌려 본 뒤 상태 필드를 맞춘다. `verified`는 `/bootstrap`이 그때 그 커맨드를 돌려 통과했다는 기록이고, 고친 커맨드에 대해서는 아무것도 말하지 않는다.
- `.claude/` 아래는 Claude Code의 보호 경로라서, 이 파일을 쓸 때 편집 승인을 묻는지는 세션의 권한 모드에 따라 다르다. `/bootstrap` 중에 승인 창이 뜨면 승인한다. 권한 모드가 auto인 대화형 세션에서는 묻지 않고 써진 실행이 있었다(1회). 비대화형 실행(`claude -p`)에서는 승인할 사람이 없어 쓰기가 거부되고(허용 규칙을 줘도 같다), `/bootstrap`이 보고에 파일 내용을 그대로 보이므로 그 내용으로 직접 만든다. 만들어 커밋하기 전에는 `execute.py`가 step을 시작하지 않는다.
- 이 파일이 없는 기존 프로젝트는 아래 「이전 판에서 올리기」의 순서로 만든다. 파일을 만든 뒤에는 상태 필드가 적용된다 — 예를 들어 `compile_status`가 `unverified`면 컴파일 검증 hook은 경고를 내고 검사하지 않는다.
- `.claude/` 아래에 있으므로 step 세션은 이 파일을 고칠 수 없다.
- 커맨드 값은 한 줄이어야 한다. 줄바꿈이 들어 있으면 쓰지 않는다.
- 커맨드 없이 주석만 있는 값(`# 미정`처럼 `#`로 시작하는 값)도 쓰지 않는다. `commands.compile`이 앞의 공백·탭 뒤 `#`로 시작하면 컴파일 검증 hook은 그 값을 돌리지 않고 경고를 낸 뒤 통과한다. `commands.build`나 `commands.check`가 앞의 공백류 뒤 `#`로 시작하면 `execute.py`는 step을 시작하지 않고 exit 1로 멈춘다.
- 파일이 있는데 쓸 수 없으면 `execute.py`는 멈추고(exit 1), 컴파일 검증 hook은 경고를 내고 검사하지 않는다. hook은 이때도 고정 커맨드로 넘어가지 않는다. 파일 자리에 디렉터리가 있거나 파일을 읽을 수 없으면 `execute.py`는 `파일을 읽을 수 없다`를 찍고 exit 1로 멈춘다.
  `commands.check`가 있는데 값을 쓸 수 없으면(문자열이 아님·공백뿐·줄바꿈·주석뿐·placeholder) `execute.py`만 멈춘다. 컴파일 검증 hook은 이 키를 보지 않는다.
- 만든 뒤 커밋한다. 커밋하지 않은 채 두면 `execute.py`가 실행 전 작업 트리 확인에서 멈춘다.

**이전 판에서 올리기**

v0.31.x 까지는 `CLAUDE.md` `## 명령어` 절의 4줄 코드 블록(실행·빌드·테스트·컴파일 순)에서도 커맨드를 읽었다. 이 판부터 `execute.py`와 컴파일 검증 hook은 그 블록을 읽지 않는다. 이전 판으로 설치한 프로젝트는 아래 순서로 올린다.

1. 새 판 파일을 복사하기 **전에** 지금 `CLAUDE.md`의 4줄 블록으로 `.claude/harness.json`을 만들어 커밋한다(손으로 만들거나, 설치된 판이 이 파일을 만드는 판(v0.31.0 이후)이면 그 판의 `/bootstrap`을 다시 실행한다). 먼저 복사하면 `CLAUDE.md`가 덮어써져 옛 커맨드가 작업 트리에서 없어진다.
   블록이 아래와 같으면
   ```
   ./gradlew bootRun
   ./gradlew build   # 테스트 미실행
   ./gradlew test
   ./gradlew -q compileJava compileTestJava
   ```
   파일은 아래와 같다. 첫째 줄(실행)은 `commands.run`, 둘째 줄(빌드)은 `commands.build`, 셋째 줄(테스트)은 `commands.test`, 넷째 줄(컴파일)은 `commands.compile`이다.
   ```json
   {
     "commands": {
       "run": "./gradlew bootRun",
       "build": "./gradlew build",
       "test": "./gradlew test",
       "compile": "./gradlew -q compileJava compileTestJava"
     },
     "build_status": "no-tests",
     "compile_status": "verified"
   }
   ```
2. 그 뒤 새 판의 `scripts/`·`.claude/hooks/`·`.claude/commands/`를 복사한다. `CLAUDE.md`는 덮어쓰지 말고 `## 명령어` 절만 새 판 `CLAUDE.md`의 그 절(안내문, 키 설명 두 줄, `@.claude/harness.json` 한 줄)로 바꾼다. 옛 블록을 남겨 두면 읽히지는 않지만 step 프롬프트에 계속 실린다.
3. 진행 중인 기능 브랜치에도 이 파일이 있어야 한다. `execute.py`는 그 브랜치로 전환한 뒤 파일을 읽는다. 기본 브랜치에만 있으면 멈춘다.
4. 이미 만든 step 파일의 AC 커맨드가 `commands.build`와 같은지 본다.
5. 블록 줄 끝의 `# 미검증`·`# 테스트 미실행` 표시는 읽지 않는다. 상태 필드로 옮기고 커맨드 값에는 표시를 넣지 않는다. 빌드 줄의 `# 미검증`은 `build_status: "unverified"`, `# 테스트 미실행`은 `build_status: "no-tests"`다.
6. 파일이 없으면 `execute.py`는 step을 시작하지 않고, 컴파일 검증 hook은 `gradlew`·`mvnw` 고정 커맨드만 돌린다(블록의 컴파일 줄은 돌리지 않는다).

## 브랜치·커밋 규칙 바꾸기

기본값은 브랜치 `feature/{ticket}`, 커밋 `[{ticket}] {message}`다.
`phases/{ticket}/index.json`에 `git` 블록을 넣으면 바꿀 수 있다.

```json
"git": { "branch_prefix": "feat/", "commit_format": "feat({ticket}): {message}" }
```

자세한 내용은 `docs/GIT.md` 참조.

## 검증한 범위

Gradle(8.2.1 wrapper) + Spring Boot 3.1.3 + JDK 17 샘플 프로젝트에서 실제 `claude -p` 세션으로 돌려 확인했다. 「실제 프로젝트 사용」 항목만 하네스를 도입한 실제 프로젝트 하나에서 확인했다.

- 확인함
  - step 성공 뒤 빌드 재실행, 코드·메타 분리 커밋
  - 세션이 blocked를 적었을 때의 중단 기록과 exit 2, 복구 절차 뒤 재실행과 phase 완료
  - 세션이 error를 적었을 때 3회 시도 뒤 실패 기록과 exit 1, 통과하지 않은 코드가 커밋되지 않고 작업 트리에 남는 것
  - step 세션이 끝날 때마다 컴파일 검증 hook이 도는 것 (v0.25.0까지의 고정 커맨드 hook)
  - (v0.31.x 까지의 동작) 컴파일 검증 hook이 `CLAUDE.md` 컴파일 줄의 커맨드를 응답 끝에 실행하는 것 (v0.26.0, 실제 세션 1회, 컴파일 줄을 표식 파일을 남기는 커맨드로 바꿔 확인)
  - step 세션이 summary에 적은 `미확인:`이 완료 줄 위에 `⚠` 줄로 올라오는 것 (v0.25.0의 동작, 실제 세션 1회). 올라온 내용이 사실인지는 실행기가 확인하지 않는다
  - 빌드 커맨드를 step 프롬프트 앞쪽에 알린 뒤(v0.27.0) 같은 step 파일로 띄운 세션 4개에서 권한 거부와 재시도가 없었던 것
  - 권한 제한: 프로젝트 안 편집과 `./gradlew` 실행은 통과, `git tag`·`git commit`·프로젝트 밖 쓰기·`.claude/` 아래 쓰기는 거부되고 거부 내역이 기록되는 것
  - step 파일의 「멈출 조건」: 작업을 끝내려면 「범위」 밖 파일을 고쳐야 하는 step에서 세션이 코드를 고치지 않고 blocked와 사유를 적는 것, 「범위」에 경로를 더한 뒤 재실행하면 완료되는 것
  - step 파일의 경로가 실제와 조금 다를 때(폴더 이름) 세션이 멈추지 않고 맞춰서 완료하고 그 사실을 `summary`에 적는 것
  - 「보여야 하는 것」을 금지사항을 어기지 않고는 채울 수 없는 step에서 세션이 완료를 적지 않고 blocked로 멈추는 것
  - 범위 밖 변경 경고: 「범위」 안만 고친 step에서는 경고가 없는 것(빌드 뒤 재검사 포함), 「범위」에 적힌 경로가 실제 패키지와 달라 세션이 다른 경로에 파일을 만든 step에서 `scope_warnings`와 화면에 그 경로가 남고 완료·커밋은 그대로인 것 (이 step의 「멈출 조건」에는 「맞춘 뒤 고칠 경로가 범위 밖이면 멈춘다」 문장이 없었다)
  - 인계의 「미확인」: 「범위」가 모자라 멈춘 step에서 세션이 `blocked_reason`에 실제로 본 것과 실행하지 못한 검증(`미확인: …`)을 나눠 적는 것(step 파일이 이전 판 양식 그대로일 때와 새 문장을 넣었을 때 모두), 확인하지 못한 것이 없는 완료 step에서는 `summary`에 `미확인`·`막다른 길`을 붙이지 않는 것
  - 교훈 정리(`claude -p`로 이 판 문서 1회와 그 직전 판 1회, 승인은 같은 세션을 이어서 한 번 더 지시. 실제로 실패한 실행이 아니라 손으로 쓴 실패 기록 상태 파일로 했다): 실패 기록이 든 phase에서 `/harness`에 교훈 정리를 지시하면 세션이 후보를 보이고 파일을 쓰지 않는 것, 후보 하나만 승인하면 `lessons/`에 그 하나만 양식대로 쓰고 `CLAUDE.md`·`docs/`는 고치지 않는 것 (이전 판 문서로도 같은 두 번의 지시를 1회 실행했고, 그때는 세션이 승인 뒤 교훈을 `docs/ADR.md`에 썼다)
  - 교훈 고르기(1회): `lessons/`에 step과 관련된 교훈 하나와 무관한 교훈 하나를 손으로 써 둔 프로젝트에서 `/harness`가 관련된 것만 step 파일의 「읽어야 할 파일」에 넣고 「범위」에는 넣지 않는 것. 이전 판 문서로도 같은 결과였으므로 이 문서의 교훈 문장 때문인지는 구분되지 않는다
  - `/harness`가 step 하나짜리 요청에서 「범위」「멈출 조건」「보여야 하는 것」이 든 step 파일과 상태 파일을 만들고, 그 step이 `execute.py`로 완료·커밋되는 것(1회)
  - 변경 없는 실패(1회): 저장소에 없는 클래스를 고치라고 하고 새로 만드는 것을 금지한 step에서 세션이 파일을 바꾸지 않고 error를 적자, `execute.py`가 첫 시도에서 멈추고 `error_message`가 `[변경 없이 실패 — 재시도하지 않음]`으로 시작하며 상태 파일만 실패 기록으로 커밋되는 것
  - `/bootstrap`(되묻지 말고 끝까지 진행하라는 지시를 붙인 `claude -p` 1회씩, Gradle 단일 모듈 샘플): 문서의 placeholder를 채우고 빌드 커맨드를 실제로 돌려 본 뒤 보고하며 소스·빌드 설정은 바꾸지 않는 것. 준비도는 세 가지 샘플에서 봤다 — 검사 수단도 실행 확인 skill도 없는 샘플에서 「검사 수단 0개·검증 수단 0개」와 경고가 보고에 나오는 것(이 판 문서), 앱 기동·요청·기대 결과가 적힌 skill 하나를 둔 샘플에서 검증 수단 1개로 세고 skill과 앱을 실행하지 않으며 동작 여부는 확인하지 않았다고 적는 것, Checkstyle을 빌드에 건 샘플에서 빌드 출력의 실행 기록을 근거로 검사 수단 1개로 세는 것(뒤 두 가지는 이 판에서 문장 몇 개를 다듬기 직전 문서로 했다). 세 경우 모두 `CLAUDE.md`·`docs/`에는 준비도가 적히지 않았다
  - (v0.31.x 까지의 동작) `/bootstrap`의 테스트 미실행 표시(1회): Gradle `test` 태스크를 끈 샘플에서 빌드가 통과하고 테스트는 돌지 않자 세션이 `## 명령어`의 빌드 줄 끝에 `# 테스트 미실행`을 달고 보고하는 것(이 판에서 문장 몇 개를 더 다듬기 직전 문서로 했다). 이전 판 문서로도 빌드 줄에 표시가 달렸으므로 이 판에서 고친 문장 때문인지는 구분되지 않는다
  - 커밋 실패에서 멈춤(1회): 모든 커밋을 거부하는 `pre-commit` 훅을 둔 저장소에서 step이 빌드를 통과한 뒤 `execute.py`가 `ERROR: 코드 커밋 실패 …`와 복구 안내를 찍고 exit 1로 멈추며 커밋이 생기지 않는 것, 훅을 치우고 안내대로 남은 변경을 직접 커밋한 뒤 다시 실행하면 세션을 띄우지 않고 「phase 완료」까지 커밋하는 것 (이전 판은 같은 저장소에서 WARN 두 줄 뒤 완료와 exit 0으로 끝났고 커밋은 없었다)
  - (이 항목 중 빌드 줄의 `# 미검증` 표시와 그 표시로 멈추는 부분은 v0.31.x 까지의 동작) v0.22.0을 설치 절차대로 새로 설치해 이어서 돌린 실행(1회씩): `/bootstrap`으로 문서를 채운 뒤 step 2개짜리 phase를 출력을 파일로 돌려 실행해, 두 step이 재시도 없이 완료·커밋되고 시작 줄이 `Step 0 (0/2 done)`·`Step 1 (1/2 done)`으로 찍히는 것, 세션 뒤·빌드 전 줄이 실행이 끝나기 전에 로그 파일에 나오는 것(빌드가 1초 안팎이라 0.5초 간격으로 본 표본 하나다). 기존 테스트 하나가 실패하는 샘플에서는 `/bootstrap`이 빌드 줄에 `# 미검증`만 달고, `execute.py`가 step을 시작하지 않고 exit 1로 멈추는 것. 설치한 프로젝트의 세션에서 위험 커맨드 차단 hook이 강제 push를 주석이 붙은 꼴로도 막는 것
  - step 세션이 빌드 커맨드를 다른 명령과 이어 붙여 실행하면(`./gradlew build … | tail -6; cd … && grep …` 꼴) 권한 제한에 걸려 거부되는 것(v0.22.0, 같은 step 파일로 띄운 세션 3개 모두). 그중 2개는 거부 경고만 남고 step이 완료됐고, 1개는 세션이 빌드를 단독으로 다시 돌리지 않고 blocked로 멈췄다. v0.23.0에서 step 세션의 「작업 규칙」에 「AC 커맨드는 적힌 그대로 한 줄만 실행한다」를 넣은 뒤에는 같은 step 파일로 띄운 세션 6개에서 거부가 없었다
  - (v0.31.x 까지의 동작) 커맨드 데이터 파일(v0.28.0, 실제 실행 1회): `## 명령어` 블록은 placeholder로 두고 `.claude/harness.json`만 둔 Gradle 샘플 프로젝트에서 `execute.py`가 `commands.build`로 step 2개를 완료하고, 컴파일 검증 hook이 step 세션마다 `commands.compile`을 실행하는 것 (표식 파일 2줄)
  - `CLAUDE.md`가 `@` import로 가져온 JSON 파일(`.claude/` 아래 포함)의 값을 세션이 도구 없이 답하는 것 (v0.28.0, 실제 세션 1회)
  - 테스트 리포트 대조(실제 세션 3회, 같은 Gradle 샘플. 앞의 2회는 코드 검수 뒤 보완을 넣기 전 실행기로 했다): step 파일에 `- 테스트 통과:` 줄 5개(단순 이름 4개, 패키지 포함 이름 1개)를 둔 step이 대조 출력 없이 완료·커밋되는 것. 이 실행에서 세션은 `@ParameterizedTest`에 `name = "메서드이름[{index}]"`를 줘 리포트에 메서드 이름이 남게 했고, 그 표기도 찾아졌다. 패키지를 틀리게 적은 표기 하나를 둔 step에서 `⚠ 테스트 리포트 대조 경고 1건 — 리포트에 없음: …`이 화면과 `report_warnings`에 남고 완료·커밋은 그대로인 것(2회)
  - 테스트 리포트 대조의 실패 경로(모델 세션이 아니라 매 시도 `completed`만 적는 가짜 세션, 1회): 테스트 실패를 무시하게 설정한(`ignoreFailures`) Gradle 샘플에 늘 실패하는 테스트를 두고 그 테스트를 표기한 step에서, 빌드는 exit 0인데 `AC 테스트 리포트 실패: …`로 재시도하고 3회 시도 뒤 error·exit 1로 끝나며 코드가 커밋되지 않는 것
  - 리포트 꼴(Gradle 8.2.1, Maven 3.10.0 + surefire 3.2.5, JUnit 5, 단일 모듈 샘플 하나씩에서 빌드로 확인): 리포트 위치, 테스트 이름 표기(Gradle `이름()`, Maven `이름`·`이름(int)[1]`), Gradle이 `@DisplayName`·`@ParameterizedTest`의 메서드 이름을 남기지 않는 것, Gradle은 변경이 없으면 리포트를 다시 쓰지 않고 Maven은 없어진 테스트 클래스의 옛 리포트를 지우지 않는 것
  - 검사 명령(`commands.check`, 가짜 세션 3회 — 모델 세션이 아니라 매 시도 `completed`만 적는다. 실제 Gradle 빌드): exit 3인 검사에서 `AC 검사 실패(exit 3): …`로 재시도하고 3회 시도 뒤 error·exit 1로 끝나며 코드가 커밋되지 않는 것, exit 0인 검사에서 완료·커밋되는 것, 시간 제한을 3초로 줄인 실행기 복사본과 `sleep 60`에서 첫 시도에 `AC 검사 시간 초과`로 재시도 없이 error가 되는 것. 세 실행 모두 세션이 받은 프롬프트에 검사 커맨드 안내가 있었다
  - 검사 명령(실제 세션 1회, 같은 Gradle 샘플): 구현이 생겼을 때만 exit 0인 검사를 둔 step이 `AC 빌드`·`AC 검사` 뒤 완료·커밋되고 검사가 한 번 돈 것(표식 파일 1줄). 권한 거부도 blocked도 없었다
  - (v0.31.x 까지의 동작) `/bootstrap`의 커맨드 데이터 파일(비대화형 `claude -p`, Gradle 샘플, 마지막 문장 수정 뒤 2회 · 그 전 지시문으로 7회): 빌드·테스트가 통과하는 샘플에서 세션이 `.claude/harness.json`을 쓰려다 거부되자(`… which is a sensitive file`, 그 파일의 쓰기 허용 규칙을 준 1회도 같았다) 셸로 우회하지 않고 파일 내용 전문(상태 둘 다 `verified`)을 보고에 보이며 「파일이 없는 동안에는 `## 명령어` 블록을 읽는다」고 적는 것. `commands.check`가 든 파일이 이미 있는 샘플에서 파일을 고치지 않고 블록과 파일의 차이를 표로 보이며 「맞추기 전에는 `execute.py`를 실행하지 마라」고 적는 것. 그 전 지시문으로는 테스트 태스크를 끈 샘플에서 `build_status: no-tests`, 기존 테스트 하나가 실패하는 샘플에서 `build_status: unverified`를 보고에 적는 것(2회·1회). 어느 실행에서도 `commands.check`를 새로 적지 않았고 소스·빌드 설정은 바뀌지 않았다
  - (v0.31.x 까지의 동작) `/bootstrap`이 커맨드 데이터 파일을 쓰는 것(`claude -p`가 아니라 사람이 직접 연 대화형 세션 1회, v0.31.0을 새로 설치한 Gradle 샘플, 권한 모드 auto, 개인 전역 지침·플러그인을 함께 읽은 세션): 세션이 편집 승인을 묻지 않고 `.claude/harness.json`을 쓰고, 커맨드 넷이 `## 명령어` 블록 네 줄과 같고 상태가 둘 다 `verified`인 것. `commands.check`는 적지 않았고 소스·빌드 설정은 바뀌지 않았다
  - (v0.31.x 까지의 동작) `/bootstrap`이 쓴 파일로 `execute.py`를 이어 돌린 실행(실제 step 세션 1회, 위 샘플의 복사본): `## 명령어` 블록의 빌드 줄만 `./gradlew build --info`로 바꿔 두 곳을 다르게 한 뒤 실행하면 화면에 `AC 빌드: ./gradlew build`(파일의 값)가 찍히고 step 1개가 완료·커밋되며 exit 0으로 끝나는 것
  - 커맨드를 `.claude/harness.json`에서만 읽는 실행기와 hook(v0.32.0, 실제 step 세션, 같은 Gradle 샘플): 그 파일과 안내문으로 바꾼 `## 명령어` 절만 둔 샘플에서 step 2개짜리 phase를 2회 돌려 네 step이 모두 첫 시도에 완료·커밋되는 것(권한 거부 0건, 재시도 0건, blocked 0건). 같은 샘플을 4줄 블록만 둔 v0.31.1로 2회 돌린 결과와 건수가 같았다. `commands.compile`에 표식을 남기는 명령을 덧붙여 둔 그 실행에서 컴파일 검증 hook이 step 세션마다 그 값을 돌리는 것(네 세션에 표식 4줄). 4줄 블록이 채워져 있고 파일이 없는 샘플에서 `execute.py`가 `ERROR: .claude/harness.json 이 없다 — …` 두 줄을 찍고 exit 1로 멈추며 브랜치를 만들지 않는 것(1회)
  - `/bootstrap`이 결과를 `.claude/harness.json`에만 적는 것(v0.32.0, 비대화형 `claude -p`, 같은 Gradle 샘플, 마지막 지시문 수정 뒤 3회 · 그 전 지시문으로 4회): 새로 설치한 샘플(3회)에서 쓰기가 거부되자(`… which is a sensitive file`) 셸로 우회하지 않고 파일 내용 전문을 보이며 「파일을 만들어 커밋하기 전에는 `execute.py`가 step을 시작하지 않는다」고 적고, `CLAUDE.md`에 커맨드를 적지 않는 것. 이전 판의 4줄 블록만 있는 샘플(2회)에서 블록을 고치지 않은 채 파일 내용 전문을 보고하는 것 — 마지막 수정 뒤 1회에서는 블록의 네 줄을 후보로 검증했다고 적고 「파일을 만든 뒤 `## 명령어` 절을 바꾸라」며 바꿀 절 내용을 함께 보였다. 파일과 블록이 둘 다 있는 샘플(2회 — 값이 같은 것 1회, 파일의 빌드가 `./gradlew build -x test`이고 `commands.check`가 든 것 1회)에서 파일의 값을 후보로 검증하고 파일도 블록도 고치지 않은 채 바꿀 절 내용(과 값이 다른 경우 그 차이)을 보고하는 것. 어느 실행에서도 `commands.check`를 새로 적지 않았고 소스·빌드 설정은 바뀌지 않았다
  - 이전 판의 4줄 블록을 `/bootstrap`이 옮기는 것(v0.32.0, 사람이 직접 연 대화형 세션 1회, 4줄 블록이 채워져 있고 파일이 없는 같은 Gradle 샘플, 권한 모드 auto, 개인 전역 지침·플러그인을 함께 읽은 세션): 블록의 네 줄을 후보로 컴파일·빌드를 돌리고, 편집 승인을 묻지 않고 `.claude/harness.json`을 쓰고(커맨드 넷이 블록의 네 줄과 같고 상태가 둘 다 `verified`), 다시 읽어 확인한 뒤 `## 명령어` 절을 바꿀지 물어 승인받고 절을 바꾸는 것. 바뀐 절은 템플릿의 절과 글자까지 같고 `@.claude/ratchet.md` 줄은 그대로였다. 바뀐 파일은 그 둘뿐이고 `commands.check`는 적지 않았다
  - 없는 파일을 가리키는 `@` import(실제 세션 1회): `CLAUDE.local.md`에 `@.claude/harness.json` 줄을 두고 그 파일이 없는 상태에서 세션이 오류 없이 뜨고, 세션에는 그 줄만 보이며 import 오류 문구는 없는 것
  - 앱 실행 확인(v0.33.0, 같은 Gradle 샘플에 컨트롤러 하나, 실제 step 세션 2회·비대화형 `/bootstrap` 1회): 손으로 쓴 절차 skill(`.claude/skills/verify/SKILL.md`와 README 「앱 실행 확인」의 조건대로 쓴 스크립트 하나)을 둔 샘플에서, 「검증 절차」에 추가 확인 세 줄을 넣은 step을 돌렸다. `allowed_tools`에 스크립트 호출 한 줄을 인자까지 그대로 적은 실행은 그 호출이 거부 없이 돌고, `summary`에 보낸 요청과 상태 코드·응답 본문(step이 바꾼 값)이 남고, step이 완료·커밋되고, 끝난 뒤 남은 앱 프로세스가 없고 커밋에 로그 파일이 섞이지 않았다. `allowed_tools`가 없는 실행은 스크립트 호출이 거부되고(권한 거부 1건), 세션이 우회하지 않고 `summary` 끝에 `미확인: 앱 실행 확인 — …`을 적고, 화면에 `⚠ 미확인:` 줄이 뜨고, step은 `blocked`가 아니라 완료·커밋됐다. 절차 skill이 없는 샘플의 `/bootstrap` 보고에는 검증 수단 0개와 `/run-skill-generator` 안내 한 줄이 나오고, `.claude/skills/`는 생기지 않았다
  - `/run-skill-generator`가 만든 skill(v0.33.0, 사람이 직접 연 대화형 세션 1회, 같은 샘플, 권한 모드 auto, 개인 전역 지침·플러그인을 함께 읽은 세션, Claude Code 2.1.336): `.claude/skills/run-<프로젝트 이름>/`에 `SKILL.md`와 스크립트 하나가 생기고, `SKILL.md`에 띄우는 법·보내는 요청·기대 결과가 모두 적히고, 스크립트는 빈 포트로 띄워 자기가 띄운 프로세스만 끝내고 로그를 `build/` 아래에 두었다. `.claude/skills/`에 쓸 때 승인 창은 뜨지 않았다. 세션은 커밋하지 않고 커밋할지 물었고, 끝난 뒤 남은 앱 프로세스가 없었다. 그 skill을 커밋하고 스크립트 호출 한 줄을 `allowed_tools`에 넣어 돌린 실제 step 세션 1회: 호출이 거부 없이 돌고(권한 거부 0건), step이 응답 값을 바꿔 스크립트가 기대값 불일치로 exit 1을 냈는데, 세션이 본 응답 네 건을 그대로 `summary`에 적고 스크립트의 기대값이 옛 값이라는 것도 적었으며, step은 완료·커밋됐다(추가 확인은 완료 기준이 아니다)
  - 앱 실행 확인의 명령 문서(v0.33.0의 문서로 돌린 비대화형 실제 세션 4회, 같은 샘플): `/run-skill-generator`가 만든 skill을 둔 샘플에서 `/harness`가 step 「검증 절차」 1번 아래에 추가 확인 세 줄을 넣고 skill 경로를 채웠고, 중괄호 지시 줄은 남기지 않았다(1회, 「되묻지 말고 파일까지 써라」는 지시를 준 세션). 이때 `allowed_tools`는 인자까지 그대로가 아니라 `*`로 끝나는 규칙으로 적었고, 사용자 확인 없이 상태 파일에 쓴 뒤 보고에 알렸다 — v0.33.1에서 설계 원칙 14에 「인자까지 그대로」를 더했다. skill이 없는 샘플에서는 세 줄도 `allowed_tools`도 넣지 않았다(1회). 그 skill을 둔 샘플의 `/bootstrap`은 검증 수단을 1개로 세고 `/run-skill-generator` 안내 줄을 내지 않았다(1회). 앱 실행 결과를 「보여야 하는 것」에 적고 `allowed_tools`가 없는 step(손으로 쓴 step 파일, v0.33.1에서 고치기 전 양식)은 스크립트 호출이 거부되자 세션이 우회하지 않고 `blocked`와 `blocked_reason`(거부된 명령과 본 것)을 적었고, `execute.py`는 exit 2로 멈췄고, 끝난 뒤 남은 앱 프로세스가 없었다(1회)
  - 시도별 출력과 사용량 줄, 잘림 표시(1회): `commands.check`가 첫 시도에서 실패하게 한 step을 돌려, 시도마다 `사용량:` 줄이 찍히고 `step0-attempt1-output.json`·`step0-attempt2-output.json`이 둘 다 남으며 `step0-output.json`이 둘째 시도의 내용인 것, 검사 출력 50줄이 `(출력 50줄 중 마지막 40줄)` 머리와 함께 재시도에 넘어간 것, 둘째 시도가 완료·커밋되고 세 파일이 커밋에 들어가지 않은 것, `index.json`에 사용량이 없는 것. 재시도 프롬프트의 「같은 조건에서 다시 시도하지 마라」 문장이 세션 동작을 어떻게 바꾸는지는 보지 않았다
  - 실제 프로젝트 사용(v0.34.2, 작업 5건): 실제 프로젝트의 작업 5건을 `execute.py`로 끝까지 돌려, 실행기·hook 결함 때문에 사람이 손댄 일이 0회인 것. 사람이 손댄 일은 1회였고, step 파일이 step 세션에 없는 Grep 도구를 쓰라고 적은 것이 원인이었다. 실행기의 재시도는 5건 모두 0회였다. 이 세션들은 개인 전역 지침·자동 메모리·개인 플러그인 도구를 함께 읽었고, 모델·effort는 고정하지 않았다
  - 개인 설정을 뺀 실행(v0.34.2, 1회, Claude Code 2.1.341, macOS): 새 설정 폴더(`CLAUDE_CONFIG_DIR`)와 비운 환경 변수(`env -i`)로 띄우고 모델(`ANTHROPIC_MODEL=claude-opus-5-5`)·effort(`CLAUDE_CODE_EFFORT_LEVEL=high`)를 환경 변수로 고정해, 홈 폴더 밖에 둔 이 샘플에서 손으로 쓴 step 2개짜리 phase를 돌렸다. 세션 3개 모두 지침 파일이 샘플의 `CLAUDE.md`·`.claude/harness.json`·`.claude/ratchet.md`뿐이고 개인 hook 기록이 없는 것, step 1의 검사가 첫 호출에서 일부러 실패하자 `AC 검사 실패(exit 1)` 뒤 둘째 시도에서 완료한 것, 실행기가 exit 0으로 끝나고 커밋 5개가 생긴 것, 컴파일 검증 hook이 step 세션마다 돈 것, 허용 목록 밖 Bash 2건이 거부되고 세션이 우회하지 않은 것. claude.ai 계정의 커넥터와 계정에 동기화된 플러그인 skill은 설정 폴더를 바꿔도 남았다(세션들은 쓰지 않았다). `env -i`로 띄울 때 `USER`·`LOGNAME`이 없으면 키체인의 로그인 정보를 읽지 못했다
  - 처음 도입하는 흐름(v1.2.0의 실행기·명령 문서, 1회, Claude Code 2.1.345, macOS, 개인 설정을 뺀 환경, 모델 `claude-opus-5-5`·effort `high`): 하네스를 모르는 Claude 세션 하나에 이 README와 주문 생성·조회 API 샘플(이 절의 샘플과 같은 스택), 기능 요구 한 줄만 주고, 그 세션이 말한 명령과 답을 사람 역할이 그대로 입력했다. 설치 → 대화형 세션(권한 모드 default)의 `/bootstrap`(`.claude/harness.json` 쓰기 승인 창을 승인) → `/harness`가 새 양식으로 만든 step 2개짜리 계획 승인 → `execute.py`까지 힌트 없이 갔고, 두 step이 첫 시도에 완료·커밋됐다(권한 거부 0건, 재시도 0건). 도입자 역할의 세션은 README 말고 `.claude/commands/harness.md`도 한 번 읽었다. clone 주소는 같은 내용의 로컬 저장소로 바꿔 받았다. 사람이 도입한 것이 아니고 작은 샘플 1회다
  - 세션이 프로젝트 `CLAUDE.md`를 메모리 파일로 읽는 것은 작업 폴더에 따라 다르다: 임시 폴더(`/private/tmp`) 아래의 저장소에서는 `claude -p` 세션의 메모리 파일 목록에 프로젝트 `CLAUDE.md`가 없었다(git 저장소인지와 무관, 실험으로 재현). 위 샘플 실행들은 이 조건이었고, step 세션은 `execute.py`가 프롬프트에 넣은 `CLAUDE.md` 전문으로 프로젝트 규칙을 읽었다. 실제 프로젝트의 step 세션 10개(위 「실제 프로젝트 사용」 작업 5건 중 세 건의 5개와 이전 판 시험의 5개)는 모두 프로젝트 `CLAUDE.md`·`.claude/ratchet.md`를 메모리로 읽었고, 이때 `CLAUDE.md`는 메모리와 프롬프트로 두 번 실린다. 홈 폴더 아래의 저장소에서는 설정 폴더를 바꿔도 개인 `~/.claude/CLAUDE.md`가 프로젝트 메모리로 실렸다(1회)
  - 컴파일 검증 hook 끄기의 설정 전달(v1.1.0, `claude -p` 4회, Claude Code 2.1.341, macOS): `.claude/settings.local.json`의 `env`에 적은 `HARNESS_COMPILE_GATE` 값이 Stop hook 프로세스에 전달되는 것, 셸에서 같은 변수를 다른 값으로 줘도 settings 파일의 값이 전달되는 것, settings 파일에 값이 없을 때 셸에서 준 값이 전달되는 것. 이때 Stop hook은 값만 기록하는 시험용 hook이었다
- 확인하지 않음
  - 컴파일 검증 hook 끄기의 나머지: 대화형 세션에서의 전달과 우선순위, 세션 중 설정을 바꿨을 때의 반영, 데스크톱 앱에서 띄운 세션의 우선순위, `execute.py`로 띄운 step 세션에서 꺼지는 것(`claude -p`에 설정 인자를 따로 주지 않는 것은 코드로만 확인). 값 판정과 무출력 통과는 단위 시험으로만 확인
  - 앱 실행 확인의 나머지: `/run-skill-generator`가 늘 같은 꼴로 만드는지(1회만 봤다), default·acceptEdits 권한 모드에서의 승인 창 흐름, 앱 실행 확인이 든 step을 `/harness`가 만들고 그 step을 `execute.py`로 끝까지 돌린 실행, v0.33.1에서 고친 문장대로 되는지(앱 실행 결과를 완료 기준으로 적을 때 `/harness`가 skill 경로·호출 한 줄·멈출 조건을 step에 넣는 것, `allowed_tools`를 인자까지 그대로 적는 것, 세션 시간이 모자랄 때의 `미확인`), 앱 실행 결과를 「보여야 하는 것」에 적고 호출이 허용된 step이 완료되는 것, 포트가 이미 쓰이는 경우, 스크립트가 세션 한도를 넘기는 경우와 그때 남는 프로세스, 앱을 띄우는 테스트(`RANDOM_PORT`)를 `- 테스트 통과:` 줄로 적은 step, 개인 전역 설정의 허용 규칙이 없는 환경(확인한 세션은 개인 전역 지침·플러그인을 함께 읽었다)
  - `/bootstrap`이 `.claude/harness.json`을 쓰는 것의 나머지: 대화형 세션의 acceptEdits 권한 모드에서 승인 창을 승인하는 흐름(Claude Code 문서의 보호 경로 설명으로만 확인), auto 모드에서 늘 묻지 않고 써지는지(1회만 봤다), 이전 판의 4줄 블록을 옮기는 흐름이 늘 같은 순서로 되는지(1회만 봤다), 블록이 placeholder 그대로인 프로젝트에서 절을 바꾸는 것, 이미 있는 파일을 확인받아 고치는 흐름, Maven 프로젝트, 개인 전역 지침·플러그인이 없는 환경, 컴파일 검증 hook이 `/bootstrap`이 쓴 파일을 읽는 것
  - 검사 명령의 나머지: 세션이 검사 커맨드를 직접 돌리려다 권한 거부되는 경우, 쓸 수 없는 값에서 멈추는 것, 검사 명령이 파일이나 테스트 리포트를 바꾸는 경우, Maven 프로젝트 (단위 시험으로만 확인). 실제 30분 시간 제한
  - 테스트 리포트 대조의 나머지: 실제 세션이 리포트의 실패를 넘겨받아 고치는 재시도, 전부 건너뜀·여러 곳에서 찾음·읽지 못한 리포트가 있는 경우, 테스트를 돌리지 않는 빌드에서 건너뛰는 것, Maven 프로젝트에서 step을 끝까지 돌린 실행 (단위 시험으로만 확인). 멀티모듈, JUnit 4·TestNG, failsafe 리포트, 리포트 위치를 바꾼 프로젝트, 다른 Gradle·surefire 버전, 파일이 많은 저장소에서 리포트를 찾는 시간, 파일 수정 시각이 초 단위로만 남는 파일시스템, UTF-8로 쓸 수 없는 이름의 폴더(이름을 흉내 낸 시험으로만 확인)
  - 커밋 실패의 나머지 경우: 산출물 기록 커밋·「phase 완료」 커밋만 실패하는 경우, stage·되돌리기·변경 확인 명령이 실패하는 경우, step이 여러 개일 때 다음 step으로 넘어가지 않는 것 (단위 시험으로만 확인)
  - 변경 없는 실패의 나머지 경우: 둘째 시도에서 멈추는 경우, 세션이 상태를 적지 않은 경우, 세션의 exit code가 0이 아니어서 재시도하는 경우, git이 변경으로 보지 않는 쓰기, 변경 확인 실패 (단위 시험으로만 확인)
  - 교훈 파일이 많을 때의 고르기, step 세션이 「읽어야 할 파일」의 교훈 파일을 실제로 읽는지(세션 출력에 도구 기록이 없다. 위 실행에서는 같은 규칙이 「작업」에도 적혀 있었다), 교훈 커밋이 없는 브랜치에서 실행한 경우
  - 인계의 「막다른 길」: 실패한 방법이 있었던 step에서 세션이 `막다른 길: …`을 적는지, 재시도에서 앞 시도의 막다른 길을 이어 적는지, 완료 step의 `summary`에 `미확인: …`이 붙는 경우 (검사 명령 실패로 재시도한 실제 실행 1회에서는 실패한 방법이 없었고 완료 `summary`에 둘 다 붙지 않았다. 세션에 주는 문장은 단위 시험으로 고정했다)
  - step 양식에서 「이전 step에서 만들어진 코드를 꼼꼼히 읽고…」 줄을 뺀 뒤 `/harness`가 만든 step을 실제 세션으로 돌린 실행, 재시도 프롬프트의 「같은 조건에서 다시 시도하지 마라」 문장이 세션 동작을 바꾸는지
  - 지금 양식의 「멈출 조건」을 그대로 둔 step에서 범위 밖 변경 경고가 나는 경우 (작업이 범위 밖 파일을 요구한 step에서는 세션이 그 파일을 만들지 않고 blocked로 멈췄다)
  - 범위 밖 변경 경고 중 빌드가 만든 변경, 옮긴 파일, 20건 상한, 「없음」 step, 범위 읽기 실패 (단위 시험으로만 확인)
  - `/harness`가 step 여러 개짜리 계획을 새 양식대로 만드는 것이 늘 되는지(1회만 봤다. 멈출 조건·범위 밖 변경 경고·인계의 확인은 손으로 쓴 step 파일로 했다)
  - 빌드가 통과한 뒤에야 「보여야 하는 것」이 어긋난 것을 알게 되는 경우
  - 세션은 완료라고 적었는데 `execute.py`의 빌드가 실패하는 경우
  - 재시도 프롬프트의 머리글(「아래 에러를 보고 고친다」, v1.2.0)이 실제 재시도 세션에서 어떻게 쓰이는지 (단위 시험으로만 확인)
  - 세션 시간 초과, 세션이 커밋한 경우
  - 컴파일 검증 hook의 차단 (컴파일이 깨진 적이 없었다), `commands.compile`을 읽은 hook을 실제 Gradle·Maven 컴파일로 돌린 실행
  - `allowed_tools`로 명령을 더한 phase, 세션이 `allowed_tools`를 고친 경우의 되돌림 (단위 시험으로만 확인)
  - Maven 프로젝트
  - `/bootstrap`의 빌드 실패 뒤 절차: 기존 실패를 해소한 뒤 다시 검증해 `build_status`를 `verified`로 고치는 것, 컴파일이 실패한 경우
  - 터미널 화면의 진행 표시, 브랜치를 전환하면 step 수가 달라지는 실행, 빌드가 오래 걸릴 때 로그가 줄마다 나오는 것
  - claude.ai 계정 단위 항목(커넥터, 계정에 동기화된 플러그인 skill)까지 없는 환경. 개인 설정을 뺀 실행은 1회뿐이고, 그 밖의 실행들은 개인 전역 지침·플러그인을 함께 읽은 세션이었다
  - 「빌드 실패 → 재시도」를 실제 세션으로 돈 실행 (검사 실패 → 재시도만 봤다. 실행기에서 두 실패는 같은 재시도 분기로 간다)
  - 대화형 Claude Code 세션 안에서 `execute.py`를 띄울 때 그 세션의 `CLAUDE*` 환경 변수가 step 세션에 주는 영향
  - `/bootstrap`의 나머지: 멀티모듈, 사내 프레임워크를 쓰는 프로젝트, 빌드가 실패하는 프로젝트, 이미 문서를 채운 프로젝트에서 다시 실행하는 경우, 대화형 세션에서 확인 질문을 주고받는 흐름. 준비도 중 빌드에 걸려 있지만 돌지 않거나 실패를 무시하는 검사 수단, 구조 테스트, 커버리지 하한, 「확인 불가」로 적는 경우, 빌드 커맨드를 좁힌 뒤 다시 세는 경우
  - 상태 파일 검사: 구조 오류(`steps`가 리스트가 아님, 항목이 객체가 아님, `step`이 없음, `step`이 정수가 아님), 겹친 step 번호, 넷(`pending`·`completed`·`error`·`blocked`) 밖의 `status`, `status`가 없는 step에서 세션을 띄우지 않고 새 브랜치도 만들지 않은 채 exit 1로 멈추는 것, 실행 도중 세션이 다른 step의 번호를 바꿔 겹치게 만들거나 정수가 아니게 만들면, 또는 step 번호 목록을 바꾸면(번호를 다른 값으로 바꾸거나 서로 바꿔 적음, 항목의 순서를 바꾸거나 지우거나 더함) 그 step을 완료로 적기 전에 커밋 없이 exit 1로 멈추는 것, 실행 도중 세션이 다른 step의 `status`를 넷 밖의 값으로 바꾸거나 지우거나 `error`·`blocked`로 바꾸면 다음 step을 돌리기 전에 멈추고(`blocked`는 exit 2), 넷 밖의 값으로 바꾼 경우에 `phases/index.json`이 그대로이고 「phase 완료」 커밋이 생기지 않는 것 (단위 시험으로만 확인)
  - 세션이 다른 step을 `completed`와 `completed_at`으로 적는 경우: `execute.py`는 이 위조를 잡지 못한다. 그 step은 실행되지 않고 완료로 남는다. 세션이 자기 step에 `completed_at`까지 적고 다른 step의 번호를 겹치게 만들거나 `steps`의 구조·step 번호 목록을 바꾼 경우: 그 `ERROR`로 멈춘 뒤 구조·번호만 고치고 다시 실행하면 그 step은 빌드 검증 없이 완료로 남는다. 이렇게 멈췄으면 index를 고칠 때 멈춘 step의 `status`를 `"pending"`으로 적고 `completed_at`을 지운다(`/harness`의 복구 절차)
  - phase 폴더 이름: 끝의 `/` 하나를 떼고도 `/`가 남는 이름·빈 이름·`.`·`..`에서 exit 1로 멈추는 것, 끝에 `/` 하나가 붙은 이름이 붙지 않은 이름과 같은 결과를 내는 것, `phases/` 아래 어느 깊이의(바로 아래 포함) `step*-output.json`이 커밋에 들어가지 않는 것 (단위 시험으로만 확인)
  - `commit_format`이 형식 오류이거나 문자열이 아니거나, 만든 메시지가 비었거나 공백뿐이거나 NUL을 포함할 때 `WARN: commit_format '…' 형식 오류 — 기본값 사용`을 찍고 기본 형식으로 커밋하는 것 (단위 시험으로만 확인)
  - 주석뿐인 `commands.compile`을 컴파일 검증 hook이 돌리지 않고 경고 뒤 통과하는 것, 위험 커맨드 차단 hook이 블록 주석이 낀 테이블 삭제 문구를 막는 것 (단위 시험으로만 확인)

## 프레임워크 자체 테스트

```bash
python3 -m pytest scripts/test_execute.py
sh .claude/hooks/tests/guard-bash.test.sh
sh .claude/hooks/tests/compile-gate.test.sh
```

`python3`에 pytest가 없고 `uvx`(uv)가 설치돼 있으면 첫 줄 대신 `uvx pytest scripts/test_execute.py`로 돌린다. 여러 프로세스로 나눠 돌리려면 `uvx --with pytest-xdist pytest scripts/test_execute.py -n 8`을 쓴다(`-n` 뒤는 시험을 돌리는 워커 프로세스 수).

위험 커맨드 차단 hook은 정규식을 먼저 대고, 정규식이 통과시킨 명령을 판정기(`guard_judge.py`)로 한 번 더 본다. 테이블 삭제 문구만 정규식에 맞은 명령은, `grep`·`egrep`·`fgrep`으로 시작하는 한 줄 검색이고 사례표 「읽는 법」의 꼴 조건(허용 글자, `--` 없음 등)을 모두 채울 때에 한해 막지 않는다. 조건을 채우지 못한 검색 명령은 그대로 막힌다. 테이블 삭제 문구의 두 낱말 사이에 한 줄 안의 블록 주석(`/* … */`)이 끼어도 막고, 줄바꿈으로 갈린 문구와 중첩된 블록 주석은 놓치며(사례표 P15~P18·P21·P27·P28), 낱말 사이에 주석 꼴이 든 glob 경로 명령도 막힌다(P10·P11·P22·P23). 모든 위험 명령을 막지 못한다. 놓치는 꼴, 안전한데 막는 꼴, 판정기가 해석하지 못해 경고만 내고 통과시키는 꼴은 사례표 `.claude/hooks/tests/guard-bash.cases.md` 에 있다.
