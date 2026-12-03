# Harness Framework (Java · Spring)

Claude Code로 Java/Spring 프로젝트를 step 단위로 자동 개발하는 오케스트레이션 프레임워크.

작업을 여러 step으로 쪼개 `phases/`에 정의하면, `execute.py`가 각 step을 독립된 Claude 세션에
순차로 전달하고, 검증 실패 시 자동 재시도하며, 성공하면 커밋 후 다음 step으로 넘어간다.

## 동작 방식

1. `phases/{ticket}/step{N}.md`에 step을 정의한다
2. `execute.py`가 각 step을 Claude Code(`claude -p`)에 순차 전달한다
3. Claude가 코드를 작성하고 **`CLAUDE.md`의 `## 명령어`에 적힌 빌드 커맨드**로 검증한다
4. Claude가 완료를 보고하면 `execute.py`가 같은 빌드 커맨드를 직접 다시 돌려 exit 0일 때만 완료로 확정한다. step 파일에 적힌 그 밖의 완료 기준(「보여야 하는 것」) 중 `- 테스트 통과:` 줄에 적힌 테스트만 `execute.py`가 빌드 뒤 테스트 리포트에서 대조하고, 나머지는 세션이 확인하며 `execute.py`는 다시 확인하지 않는다
5. 실패하면 이전 에러를 프롬프트에 피드백해 재시도한다. 시도는 첫 시도를 포함해 최대 3회다 (빌드 시간 초과·세션 시간 초과·변경 없는 실패는 재시도 없이 중단)
6. 성공하면 코드/메타데이터를 분리 커밋하고 다음 step으로 넘어간다. 끝내 실패하거나 blocked로 끝나면 `phases/` 상태 파일만 커밋하고, 빌드를 통과하지 않은 코드는 커밋하지 않고 작업 트리에 남긴다. phase 파일(`step{N}.md`·`index.json`)을 실행 전에 커밋해 두지 않았으면 첫 step의 코드 커밋에 함께 들어간다.

세션이 커밋하거나 HEAD·브랜치를 바꾸면 `execute.py`는 그 step을 재시도 없이 멈춘다 (세션이 만든 커밋은 되돌리지 않는다).
성공한 step을 커밋하다 git 명령이 실패하면 `execute.py`는 다음 step으로 넘어가지 않고 exit 1로 멈춘다 (step은 `completed`로 남고 변경은 작업 트리에 남는다. 복구는 `/harness` 문서의 「에러 복구」).
세션이 정상 종료했고 `phases/` 밖 파일을 하나도 바꾸지 않은 채 실패를 적거나 상태를 적지 않고 끝나면 `execute.py`는 남은 시도가 있어도 재시도하지 않고 그 step을 error로 멈춘다 (세션이 완료를 적은 뒤의 빌드 실패와 세션의 exit code가 0이 아니거나 없는 경우는 기존대로 재시도한다).
세션이 테스트를 지우거나 끄는 등 판정 기준을 바꾼 변경은 막지 않고 step의 `criteria_warnings`와 화면에 경고로 남긴다.
step 시작 뒤 작업 트리에 생긴 변경 중 step 파일 「범위」에 없는 경로(`phases/` 아래 제외)도 막지 않고 step의 `scope_warnings`와 화면에 경고로 남긴다. 세션이 바꿨는지 빌드가 바꿨는지 가리지 않고, 「범위」 칸이 없는 옛 양식 step은 검사하지 않는다.
step 파일 「Acceptance Criteria」 칸의 `- 테스트 통과:` 줄에 적힌 테스트가 리포트 한 곳에서 실패로 확정되면 빌드가 통과했어도 완료로 확정하지 않고 빌드 실패와 같이 재시도한다. 리포트에서 찾지 못했거나 판정하지 못한 테스트(리포트에 없음·전부 건너뜀·여러 곳에서 찾음·읽지 못한 리포트가 있어 실패를 확정하지 않음)는 막지 않고 step의 `report_warnings`와 화면에 경고로 남기며, 완료·커밋은 그대로다. `- 테스트 통과:` 줄이 없는 step은 대조하지 않는다.
step 세션은 프로젝트 폴더 안의 파일 편집과 `./gradlew`·`./mvnw` 실행만 허용된 상태로 돈다. 그 밖의 호출은 묻지 않고 거부되며, 거부 내역은 step의 `permission_denials`와 화면에 남는다 (아래 「step 세션의 권한」).

빌드툴·Java/Spring 버전·영속성·아키텍처 패턴은 고정하지 않는다. 프로젝트마다 다르므로
`/bootstrap`이 기존 소스를 분석해 문서를 채운다.

## 사전 요구사항

- [Claude Code](https://claude.ai/code) CLI v2.1.259 이상 (`execute.py`가 쓰는 권한 옵션의 최소 버전)
- Python 3 (`execute.py` 실행, 위험 커맨드 차단 hook의 판정기 `guard_judge.py`. python3 가 없으면 차단 hook은 정규식 검사만 한다. 정규식에 맞는 명령은 그대로 막고, 정규식이 통과시킨 Bash 호출에는 경고를 낸 뒤 통과시킨다)
- jq (hook의 입력 읽기·차단 결과 출력용 — 위험 커맨드 차단, 컴파일 검증. 없으면 경고 후 검사 없이 통과)
- Java + Spring 프로젝트 (Gradle Wrapper 또는 Maven Wrapper 포함)

## 설치

프로젝트 루트에 파일을 복사한다.

```bash
git clone https://github.com/yeochul-jeon/harness_java_framework.git
cp -r harness_java_framework/.claude   my-project/
cp -r harness_java_framework/docs      my-project/
cp -r harness_java_framework/scripts   my-project/
cp    harness_java_framework/CLAUDE.md my-project/
```

`execute.py`는 step마다 세션의 전체 응답을 `phases/{ticket}/step{N}-output.json`에 남긴다. 이 파일은 커밋하지 않는다.
`git status`에 계속 보이지 않게 하려면 프로젝트의 `.gitignore`에 아래 줄을 넣는다.

```
phases/**/step*-output.json
```

## 설정

프로젝트에서 Claude Code를 열고 **한 번만** 실행한다.

```
/bootstrap
```

`/bootstrap`이 기존 소스를 스캔해 빌드툴·Java/Spring 버전·영속성·패키지 구조·사내 프레임워크를
판별하고, `CLAUDE.md`와 `docs/`의 placeholder를 채운 뒤 결과를 보고한다.
보고에는 준비도도 들어간다: 빌드 커맨드와 함께 돌아 위반이면 빌드를 실패시키는 검사 수단(정적 분석·구조 테스트·커버리지 하한)과
앱을 띄워 동작을 확인하는 skill이 각각 몇 개인지 세어 적고, 둘 다 0이면 자동 실행 전에 경고한다. 경고는 보고에만 적고 실행을 막지 않는다.

빌드 커맨드는 **실제로 1회 실행해본다.** 성공하면 그대로 기록하고(테스트가 돌지 않았으면 빌드 줄에 `# 테스트 미실행`을 단다), 실패하거나 실행할 수 없으면 `# 미검증`을 달아
기록하고 확인을 요청한다. `# 미검증`이 남아 있으면 `execute.py`가 step을 실행하지 않고 멈춘다.
이 값이 틀리면 모든 step의 AC가 틀리기 때문이다.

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

`phases/` 밖에 커밋되지 않은 변경(미추적 파일 포함)이 있으면 `execute.py`는 목록을 보이고 멈춘다.
`/bootstrap`이 채운 문서를 포함해 그런 변경은 먼저 커밋한 뒤 실행한다.

변경 사항 리뷰는 `/review`.

phase가 끝난 뒤 `/harness`에서 교훈 정리를 지시하면, 세션이 상태 파일의 기록에서 다음 티켓에도 필요한 교훈 후보를 보이고 사용자가 고른 것만 `lessons/`에 파일로 쓴다.
쓴 파일은 사용자가 커밋한다. 다음 티켓의 `/harness`는 step을 설계할 때 그 step에 맞는 교훈만 골라 step 파일의 「읽어야 할 파일」에 넣는다.

## 구성

```
CLAUDE.md                     # 프로젝트 규칙 + 명령어 (검증 커맨드의 단일 진실원 — .claude/harness.json이 있으면 그 파일)
docs/
├── PRD.md                    # 무엇을 왜 만드는가
├── ARCHITECTURE.md           # 디렉토리 구조·패턴·데이터 흐름
├── ADR.md                    # 기술 선택과 트레이드오프
├── API_GUIDE.md              # URI·상태코드·에러 포맷·페이징 규약
├── GIT.md                    # 브랜치·커밋 규칙
└── STACK_PROFILE.md          # 사내/공용 프레임워크 설정 (선택 — 미사용 시 삭제)
.claude/
├── commands/{bootstrap,harness,review}.md
├── harness.json              # 커맨드 데이터 파일 (선택 — 틀에 들어 있지 않다. 손으로 만든다)
└── settings.json             # Stop hook(컴파일 검증, hooks/compile-gate.sh) + 위험 커맨드 차단(hooks/guard-bash.sh + hooks/guard_judge.py)
scripts/
├── execute.py                # step 실행기
└── test_execute.py           # 실행기 테스트
lessons/                      # 티켓 간 교훈 (틀에 들어 있지 않다 — 첫 교훈을 쓸 때 프로젝트에서 생긴다)
```

`docs/*.md`는 **매 step 프롬프트에 전부 주입된다.** 문서를 늘릴수록 토큰을 쓰고 신호가 희석되므로
필요한 것만 남긴다.
`lessons/`는 주입되지 않는다. `/harness`가 step마다 맞는 교훈만 「읽어야 할 파일」에 넣는다.

## step 세션의 권한

`execute.py`는 step 세션을 `--permission-mode acceptEdits --permission-prompts none`으로 띄운다.

- 허용: 프로젝트 폴더 안의 파일 읽기·편집, 프로젝트 폴더 안의 `mkdir`·`mv`·`rm` 같은 파일 명령, 읽기 전용 명령, `./gradlew …`, `./mvnw …`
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

## 컴파일 검증 hook

Claude가 응답을 끝낼 때마다 프로젝트 루트에서 컴파일 커맨드를 돌린다.
실패하면 응답 종료를 한 번 막고 컴파일 오류 출력의 끝 200줄을 Claude에게 전달해 이어서 고치게 한다.

- 한 번 막은 뒤 이어진 응답은 다시 검사하지 않는다. 다음 입력 뒤에 다시 검사한다.
- 컴파일이 원래 깨져 있는 저장소에서는 응답마다 컴파일 1회와 추가 응답 1회가 더 든다.
  먼저 컴파일을 고치거나, 고칠 때까지 `.claude/settings.json`의 Stop 항목을 빼 둔다.
- 컴파일이 600초를 넘거나 jq가 없으면 검사 없이 통과한다.
- `.claude/harness.json`이 없으면 돌리는 커맨드는 `CLAUDE.md` `## 명령어` 코드 블록의 넷째 줄(컴파일)이다. 컴파일 줄에 적힌 커맨드는 응답이 끝날 때마다 프로젝트 루트에서 그대로 실행된다.
- 컴파일 줄을 쓸 수 없으면 — `CLAUDE.md`·`## 명령어` 절·코드 블록이 없거나, 블록이 네 줄이 아니거나, 넷째 줄이 `{`(placeholder)나 `#`로 시작하면 —
  `gradlew`가 있을 때 `sh ./gradlew -q compileJava compileTestJava`, 없고 `mvnw`가 있을 때 `sh ./mvnw -q test-compile`을 돌린다. 둘 다 없으면 검사하지 않는다.
  이때 `## 명령어` 절은 있는데 컴파일 줄을 읽지 못한 것이면 검사하지 못했다는 경고를 내고 통과한다.
- 다른 빌드 도구를 쓰는 프로젝트는 컴파일 줄에 그 도구의 컴파일 커맨드를 적는다.
- `.claude/harness.json`이 있으면 그 파일의 `commands.compile`을 돌리고, `CLAUDE.md` 컴파일 줄과 위의 고정 커맨드는 쓰지 않는다.
  `compile_status`가 `unverified`면 컴파일을 돌리지 않고 검사하지 않았다는 경고를 내고 통과한다.
  파일이 깨졌으면 — JSON으로 읽을 수 없거나, `commands.compile`이 없거나 비었거나 줄바꿈이 들어 있거나, `compile_status`가 모르는 값이면 — 경고를 내고 검사하지 않는다. 이때도 컴파일 줄이나 고정 커맨드로 넘어가지 않는다.
- 항상 프로젝트 루트에서 컴파일한다. 세션 중 worktree로 옮겨도 세션을 시작한 프로젝트 루트를 컴파일한다.
- `execute.py`가 띄우는 step 세션에서도 돈다.

## 커맨드 데이터 파일 (선택)

프로젝트 루트의 `.claude/harness.json`에 커맨드를 적어 두면 `CLAUDE.md` `## 명령어` 블록 대신 이 파일을 쓴다.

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
- 컴파일 검증 hook은 `commands.compile`과 `compile_status`(`verified`·`unverified`)를 읽는다.
- 파일이 없으면 전과 같이 `CLAUDE.md` `## 명령어` 블록을 쓴다.
- `/bootstrap`은 아직 이 파일을 만들지 않는다. 손으로 만든다.
- `.claude/` 아래에 있으므로 step 세션은 이 파일을 고칠 수 없다.
- 커맨드 값은 한 줄이어야 한다. 줄바꿈이 들어 있으면 쓰지 않는다.
- 파일이 있는데 쓸 수 없으면 `execute.py`는 멈추고(exit 1), 컴파일 검증 hook은 경고를 내고 검사하지 않는다. 어느 쪽도 `CLAUDE.md` `## 명령어` 블록으로 넘어가지 않는다.
- 만든 뒤 커밋한다. 커밋하지 않은 채 두면 `execute.py`가 실행 전 작업 트리 확인에서 멈춘다.

## 브랜치·커밋 규칙 바꾸기

기본값은 브랜치 `feature/{ticket}`, 커밋 `[{ticket}] {message}`다.
`phases/{ticket}/index.json`에 `git` 블록을 넣으면 바꿀 수 있다.

```json
"git": { "branch_prefix": "feat/", "commit_format": "feat({ticket}): {message}" }
```

자세한 내용은 `docs/GIT.md` 참조.

## 검증한 범위

Gradle(8.2.1 wrapper) + Spring Boot 3.1.3 + JDK 17 샘플 프로젝트에서 실제 `claude -p` 세션으로 돌려 확인했다.

- 확인함
  - step 성공 뒤 빌드 재실행, 코드·메타 분리 커밋
  - 세션이 blocked를 적었을 때의 중단 기록과 exit 2, 복구 절차 뒤 재실행과 phase 완료
  - 세션이 error를 적었을 때 3회 시도 뒤 실패 기록과 exit 1, 통과하지 않은 코드가 커밋되지 않고 작업 트리에 남는 것
  - step 세션이 끝날 때마다 컴파일 검증 hook이 도는 것 (v0.25.0까지의 고정 커맨드 hook)
  - 컴파일 검증 hook이 `CLAUDE.md` 컴파일 줄의 커맨드를 응답 끝에 실행하는 것 (v0.26.0, 실제 세션 1회, 컴파일 줄을 표식 파일을 남기는 커맨드로 바꿔 확인)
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
  - `/bootstrap`의 테스트 미실행 표시(1회): Gradle `test` 태스크를 끈 샘플에서 빌드가 통과하고 테스트는 돌지 않자 세션이 `## 명령어`의 빌드 줄 끝에 `# 테스트 미실행`을 달고 보고하는 것(이 판에서 문장 몇 개를 더 다듬기 직전 문서로 했다). 이전 판 문서로도 빌드 줄에 표시가 달렸으므로 이 판에서 고친 문장 때문인지는 구분되지 않는다
  - 커밋 실패에서 멈춤(1회): 모든 커밋을 거부하는 `pre-commit` 훅을 둔 저장소에서 step이 빌드를 통과한 뒤 `execute.py`가 `ERROR: 코드 커밋 실패 …`와 복구 안내를 찍고 exit 1로 멈추며 커밋이 생기지 않는 것, 훅을 치우고 안내대로 남은 변경을 직접 커밋한 뒤 다시 실행하면 세션을 띄우지 않고 「phase 완료」까지 커밋하는 것 (이전 판은 같은 저장소에서 WARN 두 줄 뒤 완료와 exit 0으로 끝났고 커밋은 없었다)
  - v0.22.0을 설치 절차대로 새로 설치해 이어서 돌린 실행(1회씩): `/bootstrap`으로 문서를 채운 뒤 step 2개짜리 phase를 출력을 파일로 돌려 실행해, 두 step이 재시도 없이 완료·커밋되고 시작 줄이 `Step 0 (0/2 done)`·`Step 1 (1/2 done)`으로 찍히는 것, 세션 뒤·빌드 전 줄이 실행이 끝나기 전에 로그 파일에 나오는 것(빌드가 1초 안팎이라 0.5초 간격으로 본 표본 하나다). 기존 테스트 하나가 실패하는 샘플에서는 `/bootstrap`이 빌드 줄에 `# 미검증`만 달고, `execute.py`가 step을 시작하지 않고 exit 1로 멈추는 것. 설치한 프로젝트의 세션에서 위험 커맨드 차단 hook이 강제 push를 주석이 붙은 꼴로도 막는 것
  - step 세션이 빌드 커맨드를 다른 명령과 이어 붙여 실행하면(`./gradlew build … | tail -6; cd … && grep …` 꼴) 권한 제한에 걸려 거부되는 것(v0.22.0, 같은 step 파일로 띄운 세션 3개 모두). 그중 2개는 거부 경고만 남고 step이 완료됐고, 1개는 세션이 빌드를 단독으로 다시 돌리지 않고 blocked로 멈췄다. v0.23.0에서 step 세션의 「작업 규칙」에 「AC 커맨드는 적힌 그대로 한 줄만 실행한다」를 넣은 뒤에는 같은 step 파일로 띄운 세션 6개에서 거부가 없었다
  - 커맨드 데이터 파일(v0.28.0, 실제 실행 1회): `## 명령어` 블록은 placeholder로 두고 `.claude/harness.json`만 둔 Gradle 샘플 프로젝트에서 `execute.py`가 `commands.build`로 step 2개를 완료하고, 컴파일 검증 hook이 step 세션마다 `commands.compile`을 실행하는 것 (표식 파일 2줄)
  - `CLAUDE.md`가 `@` import로 가져온 JSON 파일(`.claude/` 아래 포함)의 값을 세션이 도구 없이 답하는 것 (v0.28.0, 실제 세션 1회)
  - 테스트 리포트 대조(실제 세션 3회, 같은 Gradle 샘플. 앞의 2회는 코드 검수 뒤 보완을 넣기 전 실행기로 했다): step 파일에 `- 테스트 통과:` 줄 5개(단순 이름 4개, 패키지 포함 이름 1개)를 둔 step이 대조 출력 없이 완료·커밋되는 것. 이 실행에서 세션은 `@ParameterizedTest`에 `name = "메서드이름[{index}]"`를 줘 리포트에 메서드 이름이 남게 했고, 그 표기도 찾아졌다. 패키지를 틀리게 적은 표기 하나를 둔 step에서 `⚠ 테스트 리포트 대조 경고 1건 — 리포트에 없음: …`이 화면과 `report_warnings`에 남고 완료·커밋은 그대로인 것(2회)
  - 테스트 리포트 대조의 실패 경로(모델 세션이 아니라 매 시도 `completed`만 적는 가짜 세션, 1회): 테스트 실패를 무시하게 설정한(`ignoreFailures`) Gradle 샘플에 늘 실패하는 테스트를 두고 그 테스트를 표기한 step에서, 빌드는 exit 0인데 `AC 테스트 리포트 실패: …`로 재시도하고 3회 시도 뒤 error·exit 1로 끝나며 코드가 커밋되지 않는 것
  - 리포트 꼴(Gradle 8.2.1, Maven 3.10.0 + surefire 3.2.5, JUnit 5, 단일 모듈 샘플 하나씩에서 빌드로 확인): 리포트 위치, 테스트 이름 표기(Gradle `이름()`, Maven `이름`·`이름(int)[1]`), Gradle이 `@DisplayName`·`@ParameterizedTest`의 메서드 이름을 남기지 않는 것, Gradle은 변경이 없으면 리포트를 다시 쓰지 않고 Maven은 없어진 테스트 클래스의 옛 리포트를 지우지 않는 것
- 확인하지 않음
  - 테스트 리포트 대조의 나머지: 실제 세션이 리포트의 실패를 넘겨받아 고치는 재시도, 전부 건너뜀·여러 곳에서 찾음·읽지 못한 리포트가 있는 경우, 테스트를 돌리지 않는 빌드에서 건너뛰는 것, Maven 프로젝트에서 step을 끝까지 돌린 실행 (단위 시험으로만 확인). 멀티모듈, JUnit 4·TestNG, failsafe 리포트, 리포트 위치를 바꾼 프로젝트, 다른 Gradle·surefire 버전, 파일이 많은 저장소에서 리포트를 찾는 시간, 파일 수정 시각이 초 단위로만 남는 파일시스템, UTF-8로 쓸 수 없는 이름의 폴더(이름을 흉내 낸 시험으로만 확인)
  - 커밋 실패의 나머지 경우: 산출물 기록 커밋·「phase 완료」 커밋만 실패하는 경우, stage·되돌리기·변경 확인 명령이 실패하는 경우, step이 여러 개일 때 다음 step으로 넘어가지 않는 것 (단위 시험으로만 확인)
  - 변경 없는 실패의 나머지 경우: 둘째 시도에서 멈추는 경우, 세션이 상태를 적지 않은 경우, 세션의 exit code가 0이 아니어서 재시도하는 경우, git이 변경으로 보지 않는 쓰기, 변경 확인 실패 (단위 시험으로만 확인)
  - 교훈 파일이 많을 때의 고르기, step 세션이 「읽어야 할 파일」의 교훈 파일을 실제로 읽는지(세션 출력에 도구 기록이 없다. 위 실행에서는 같은 규칙이 「작업」에도 적혀 있었다), 교훈 커밋이 없는 브랜치에서 실행한 경우
  - 인계의 「막다른 길」: 실패한 방법이 있었던 step에서 세션이 `막다른 길: …`을 적는지, 재시도에서 앞 시도의 막다른 길을 이어 적는지, 완료 step의 `summary`에 `미확인: …`이 붙는 경우 (실패나 재시도를 거친 실제 실행이 없었다. 세션에 주는 문장은 단위 시험으로 고정했다)
  - 지금 양식의 「멈출 조건」을 그대로 둔 step에서 범위 밖 변경 경고가 나는 경우 (작업이 범위 밖 파일을 요구한 step에서는 세션이 그 파일을 만들지 않고 blocked로 멈췄다)
  - 범위 밖 변경 경고 중 빌드가 만든 변경, 옮긴 파일, 20건 상한, 「없음」 step, 범위 읽기 실패 (단위 시험으로만 확인)
  - `/harness`가 step 여러 개짜리 계획을 새 양식(「범위」「멈출 조건」「보여야 하는 것」)대로 만들어 내는지 (멈출 조건·범위 밖 변경 경고·인계의 확인은 손으로 쓴 step 파일로 했다)
  - 빌드가 통과한 뒤에야 「보여야 하는 것」이 어긋난 것을 알게 되는 경우
  - 세션은 완료라고 적었는데 `execute.py`의 빌드가 실패하는 경우
  - 세션 시간 초과, 세션이 커밋한 경우
  - 컴파일 검증 hook의 차단 (컴파일이 깨진 적이 없었다), 컴파일 줄을 읽은 hook을 실제 Gradle·Maven 컴파일로 돌린 실행
  - `allowed_tools`로 명령을 더한 phase, 세션이 `allowed_tools`를 고친 경우의 되돌림 (단위 시험으로만 확인)
  - Maven 프로젝트
  - `/bootstrap`의 빌드 실패 뒤 절차: 기존 실패를 해소한 뒤 다시 검증해 `# 미검증`을 지우는 것, 컴파일이 실패한 경우
  - 터미널 화면의 진행 표시, 브랜치를 전환하면 step 수가 달라지는 실행, 빌드가 오래 걸릴 때 로그가 줄마다 나오는 것
  - 개인 전역 지침·플러그인이 없는 환경 (위 실행들은 그것들을 함께 읽은 세션이었다)
  - 세션이 프로젝트 `CLAUDE.md`를 메모리 파일로 읽는 것: 위 실제 실행들에 쓴 샘플 프로젝트(임시 폴더의 복제본)에서는 `claude -p` 세션의 메모리 파일 목록에 프로젝트 `CLAUDE.md`가 없었다(원인 미확인). step 세션은 `execute.py`가 프롬프트에 넣은 `CLAUDE.md` 전문으로 프로젝트 규칙을 읽었다
  - `/bootstrap`의 나머지: 멀티모듈, 사내 프레임워크를 쓰는 프로젝트, 빌드가 실패하는 프로젝트, 이미 문서를 채운 프로젝트에서 다시 실행하는 경우, 대화형 세션에서 확인 질문을 주고받는 흐름. 준비도 중 빌드에 걸려 있지만 돌지 않거나 실패를 무시하는 검사 수단, 구조 테스트, 커버리지 하한, 「확인 불가」로 적는 경우, 빌드 커맨드를 좁힌 뒤 다시 세는 경우

## 프레임워크 자체 테스트

```bash
python3 -m pytest scripts/test_execute.py
sh .claude/hooks/tests/guard-bash.test.sh
sh .claude/hooks/tests/compile-gate.test.sh
```

위험 커맨드 차단 hook은 정규식을 먼저 대고, 정규식이 통과시킨 명령을 판정기(`guard_judge.py`)로 한 번 더 본다. 모든 위험 명령을 막지 못한다. 놓치는 꼴, 안전한데 막는 꼴, 판정기가 해석하지 못해 경고만 내고 통과시키는 꼴은 사례표 `.claude/hooks/tests/guard-bash.cases.md` 에 있다.
