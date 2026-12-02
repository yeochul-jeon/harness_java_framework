이 프로젝트는 Harness 프레임워크를 사용한다. 아래 워크플로우에 따라 작업을 진행하라.

---

## 워크플로우

### A. 탐색

`/docs/` 하위 문서(PRD, ARCHITECTURE, ADR 등)와 `CLAUDE.md`를 읽고 프로젝트의 기획·아키텍처·설계 의도를 파악한다. 필요시 Explore 에이전트를 병렬로 사용한다.

문서가 placeholder(`{...}`)로 남아 있거나 `CLAUDE.md`의 `## 명령어`가 비어 있으면 **여기서 멈추고** `/bootstrap`을 먼저 실행하라고 사용자에게 알린다. 검증 커맨드를 모르는 상태로 step을 설계하면 모든 AC가 틀린다.

빌드 커맨드에 `# 미검증` 표시가 붙어 있으면 그 커맨드로 step을 설계하지 마라. **여기서 멈추고** 사용자에게 알린다 — AC를 좁힐지, 기존 실패를 먼저 해소할지는 사용자가 결정할 사항이다.

### B. 논의

구현을 위해 구체화하거나 기술적으로 결정해야 할 사항이 있으면 사용자에게 제시하고 논의한다.

### C. Step 설계

사용자가 구현 계획 작성을 지시하면 여러 step으로 나뉜 초안을 작성해 피드백을 요청한다.

설계 원칙:

1. **Scope 최소화** — 하나의 step에서 하나의 레이어 또는 모듈만 다룬다. 여러 모듈을 동시에 수정해야 하면 step을 쪼갠다.
2. **자기완결성** — 각 step 파일은 독립된 Claude 세션에서 실행된다. "이전 대화에서 논의한 바와 같이" 같은 외부 참조는 금지한다. 필요한 정보는 전부 파일 안에 적는다.
3. **사전 준비 강제** — 관련 문서 경로와 이전 step에서 생성/수정된 파일 경로를 명시한다. 세션이 코드를 읽고 맥락을 파악한 뒤 작업하도록 유도한다.
4. **시그니처 수준 지시** — 함수/클래스의 인터페이스만 제시하고 내부 구현은 에이전트 재량에 맡긴다. 단, 설계 의도에서 벗어나면 안 되는 핵심 규칙(멱등성, 보안, 데이터 무결성 등)은 반드시 명시한다.
5. **AC는 실행 가능한 커맨드** — "~가 동작해야 한다" 같은 추상적 서술이 아닌 실제 실행 가능한 검증 커맨드를 포함한다. 커맨드는 **`CLAUDE.md`의 `## 명령어` 섹션에 적힌 것을 그대로** 쓴다. 지어내지 마라. 그 섹션이 비어 있거나 `# 미검증` 표시가 있으면 `/bootstrap`을 먼저 실행하라고 사용자에게 알린다. 커맨드 아래에 「보여야 하는 것」(무엇이 보이면 끝인가)을 적는다. 빌드 통과만으로 구분되지 않는 step은 그 step에서만 확인되는 결과를 적고, 빌드 출력이나 테스트 리포트에서 확인되는 것으로 고른다. 기존 테스트 수에 따라 달라지는 총 개수보다 이 step이 더하는 테스트의 이름과 통과 여부를 적는다. execute.py는 빌드 커맨드만 다시 돌리므로 이 결과는 세션이 확인한다.
6. **주의사항은 구체적으로** — "조심해라" 대신 "X를 하지 마라. 이유: Y" 형식으로 적는다.
7. **네이밍** — step name은 kebab-case slug로, 해당 step의 핵심 모듈/작업을 한두 단어로 표현한다 (예: `project-setup`, `api-layer`, `auth-flow`).
8. **범위는 경로 목록** — step이 만들거나 고치는 경로를 한 줄에 하나씩 적는다. 산문으로 쓰지 않는다. 이유: 문자열 비교로 확인할 수 있어야 한다. 표기는 D-3의 「범위」 칸 규칙을 따른다.
9. **멈출 조건을 적는다** — 세션이 추측으로 진행하면 안 되는 경우와 그때 무엇을 기록할지를 step마다 적는다. 기본 세 줄에 그 step 고유의 조건을 더한다. 이름·경로가 조금 다른 것처럼 코드를 확인하면 풀리는 차이는 멈출 조건이 아니다.
10. **원인을 모르는 버그는 조사 step을 먼저** — 원인 가설을 「작업」에 적어 고치게 하지 않는다. 재현하고 원인 후보와 근거를 보고하는 step을 먼저 두고, 고치는 step은 그 뒤에 둔다. 조사 step은 「범위」가 비어도 된다. 원인을 확정하지 못하면 재현 결과와 근거가 붙은 후보가 완료 산출물이다. 조사 step의 「보여야 하는 것」은 빌드 출력이 아니어도 된다 — 재현한 커맨드와 그 출력, 보고에 들어 있어야 할 항목을 적는다. `summary`는 한 줄이므로 자세한 보고가 필요하면 보고 파일 경로를 「범위」에 넣는다.

### D. 파일 생성

사용자가 승인하면 아래 파일들을 생성한다.

#### D-1. `phases/index.json` (전체 현황)

여러 task를 관리하는 top-level 인덱스. 이미 존재하면 `phases` 배열에 새 항목을 추가한다.

```json
{
  "phases": [
    {
      "dir": "0-mvp",
      "status": "pending"
    }
  ]
}
```

- `dir`: task 디렉토리명 = Jira 티켓 번호(또는 slug).
- `status`: `"pending"` | `"completed"` | `"error"` | `"blocked"`. execute.py가 실행 중 자동으로 업데이트한다.
- 타임스탬프(`completed_at`, `failed_at`, `blocked_at`)는 execute.py가 상태 변경 시 자동 기록한다. 생성 시 넣지 않는다.

#### D-2. `phases/{ticket}/index.json` (task 상세)

```json
{
  "project": "<프로젝트명>",
  "phase": "<ticket>",
  "steps": [
    { "step": 0, "name": "project-setup", "status": "pending" },
    { "step": 1, "name": "domain-model", "status": "pending" },
    { "step": 2, "name": "order-service", "status": "pending" }
  ]
}
```

필드 규칙:

- `project`: 프로젝트명 (CLAUDE.md 참조).
- `phase`: 티켓 번호(또는 slug). 디렉토리명과 일치시킨다.
- `allowed_tools`: 선택. step 세션에 기본 허용(프로젝트 안 편집, `./gradlew`·`./mvnw`) 밖의 명령이 필요할 때만 넣는다. 권한 규칙 문자열 배열이다 — 예: `"allowed_tools": ["Bash(docker compose *)"]`. `-`로 시작하는 값과 빈 값은 실행 전에 오류로 멈춘다.
- `git`: 선택. 브랜치·커밋 형식을 바꿀 때만 넣는다. 기본값은 `docs/GIT.md` 참조.
  ```json
  "git": { "branch_prefix": "feature/", "commit_format": "[{ticket}] {message}" }
  ```
- `steps[].step`: 0부터 시작하는 순번.
- `steps[].name`: kebab-case slug.
- `steps[].status`: 초기값은 모두 `"pending"`.

상태 전이와 자동 기록 필드:

| 전이 | 기록되는 필드 | 기록 주체 |
|------|-------------|----------|
| → `completed` | `completed_at`, `summary` | Claude 세션 (summary), execute.py (timestamp) |
| → `error` | `failed_at`, `error_message` | Claude 세션 (message), execute.py (timestamp) |
| → `blocked` | `blocked_at`, `blocked_reason` | Claude 세션 (reason), execute.py (timestamp) |

`summary`는 step 완료 시 산출물을 한 줄로 요약한 것으로, execute.py가 다음 step 프롬프트에 컨텍스트로 누적 전달한다. 따라서 다음 step에 유용한 정보(생성된 파일, 핵심 결정 등)를 담아야 한다.

`created_at`은 execute.py가 최초 실행 시 task 레벨에 한 번만 기록한다. step 레벨의 `started_at`도 execute.py가 각 step 시작 시 자동 기록한다. 생성 시 넣지 않는다.

`criteria_warnings`는 execute.py가 step에 기록하는 판정 기준 변경 경고 목록이다(E절 참조). 경고가 없으면 필드를 지우고, 세션이 적은 값은 덮어쓴다. 생성 시 넣지 않는다.

`permission_denials`는 execute.py가 step에 기록하는 권한 거부 내역(마지막 시도 기준, `도구: 명령 또는 경로`)이다. 거부가 없으면 필드를 지우고, 세션이 적은 값은 덮어쓴다. 생성 시 넣지 않는다.

#### D-3. `phases/{ticket}/step{N}.md` (각 step마다 1개)

````markdown
# Step {N}: {이름}

## 읽어야 할 파일

먼저 아래 파일들을 읽고 프로젝트의 아키텍처와 설계 의도를 파악하라:

- `/docs/ARCHITECTURE.md`
- `/docs/ADR.md`
- {해당되면 `/docs/API_GUIDE.md`, `/docs/STACK_PROFILE.md`}
- {이전 step에서 생성/수정된 파일 경로}

이전 step에서 만들어진 코드를 꼼꼼히 읽고, 설계 의도를 이해한 뒤 작업하라.

## 작업

{구체적인 구현 지시. 파일 경로, 클래스/함수 시그니처, 로직 설명을 포함.
코드 스니펫은 인터페이스/시그니처 수준만 제시하고, 구현체는 에이전트에게 맡겨라.
단, 설계 의도에서 벗어나면 안 되는 핵심 규칙은 명확히 박아넣어라.}

## 범위

이 step이 만들거나 고치는 경로다.

- `{저장소 루트 기준 상대 경로 또는 glob. 예: src/main/java/com/example/order/**}`
- `{예: src/test/java/com/example/order/OrderServiceTest.java}`

여기 없는 경로는 고치지 않는다. `phases/{ticket}/index.json`의 이 step 항목(`status`와 결과 필드)은 범위와 무관하게 갱신한다. 다른 step 항목·`allowed_tools`·다른 phase는 고치지 않는다.

## Acceptance Criteria

```bash
{CLAUDE.md `## 명령어`의 빌드 커맨드}   # execute.py가 세션 뒤 같은 커맨드를 다시 돌려 완료를 판정한다
```

위 커맨드가 exit 0이고 아래가 보이면 끝이다. execute.py는 위 커맨드만 다시 돌린다. 아래는 직접 확인한 뒤에만 `completed`를 적는다.

- {보여야 하는 것. 이 step에서만 확인되는 결과를 빌드 출력이나 테스트 리포트에서 확인되는 꼴로 적는다. 예: 테스트 리포트에 `OrderServiceTest`의 `cancelRestoresStock`·`cancelTwiceIsRejected`가 있고 둘 다 통과}

## 멈출 조건

아래 중 하나에 해당하면 더 진행하지 않는다. AC가 통과해도 `completed`를 적지 않는다. `"status": "blocked"`, `"blocked_reason"`에 해당 조건과 실제로 본 것을 적고 즉시 중단한다. 우회하거나 추측으로 채우지 않는다.

- 「범위」 안에서는 필수 작업이나 검증을 마칠 수 없다(범위를 넓혀야 한다).
- 이 파일의 지시가 코드의 실제 상태와 다르고, 그 차이가 사용자 결정이 필요한 것이다. 이름·경로만 다르면 코드를 확인해 맞추고 계속한다. 맞춘 뒤 고칠 경로가 「범위」 밖이면 위 조건에 따라 멈춘다. 필수 인터페이스나 설계 전제가 다르면 멈춘다.
- 필수 작업이나 검증에 필요한 인증·설정을 세션 안에서 해결할 수 없다(API 키, 외부 인증, 수동 설정 등).
- {이 step 고유의 조건. 예: DB 스키마를 바꿔야 한다}

## 검증 절차

1. 위 AC 커맨드를 실행하고 「보여야 하는 것」을 확인한다.
2. 아키텍처 체크리스트를 확인한다:
   - ARCHITECTURE.md 디렉토리 구조를 따르는가?
   - ADR 기술 스택을 벗어나지 않았는가?
   - CLAUDE.md CRITICAL 규칙을 위반하지 않았는가?
   - STACK_PROFILE.md가 있다면, 프레임워크가 이미 제공하는 기능을 중복 구현하지 않았는가?
3. 결과에 따라 `phases/{ticket}/index.json`의 해당 step을 업데이트한다:
   - 「멈출 조건」에 해당 → 그 칸에 적힌 대로 `blocked`를 기록하고 즉시 중단
   - 성공 → `"status": "completed"`, `"summary": "산출물과 확인한 결과 한 줄 요약"`
   - 수정 3회 시도 후에도 실패 → `"status": "error"`, `"error_message": "구체적 에러 내용"`

## 금지사항

- {이 step에서 하지 말아야 할 것. "X를 하지 마라. 이유: Y" 형식. 고치면 안 되는 경로는 여기가 아니라 「범위」로 정한다}
- 기존 테스트를 깨뜨리지 마라
````

「범위」 칸의 표기 규칙:

- 저장소 루트 기준 상대 경로를 백틱으로 감싸 한 줄에 하나씩 적는다. 구분자는 `/`다.
- `*`는 한 경로 요소 안에서, `**`는 여러 디렉터리에 걸쳐 맞는다. `...`나 중괄호 줄임을 쓰지 않고 실제 경로를 적는다.
- 새로 만드는 파일, 지우는 파일, 옮기는 파일의 양쪽 경로를 모두 넣는다. step에 필요한 빌드 파일·리소스·마이그레이션도 넣는다.
- 읽기만 하는 파일과 빌드 산출물은 넣지 않는다.
- 고치는 파일이 없는 조사 step은 목록 대신 「없음」이라고 적는다.
- execute.py는 이 목록으로 변경을 거르지 않는다. 지키는 것은 세션이고, 확인은 사람이 한다.

「범위」「멈출 조건」 칸과 「보여야 하는 것」이 없는 옛 양식의 step 파일도 그대로 실행된다. execute.py는 step 파일의 제목을 읽지 않는다.

### E. 실행

```bash
python3 scripts/execute.py {ticket}        # 순차 실행
python3 scripts/execute.py {ticket} --push  # 실행 후 push
```

execute.py가 자동으로 처리하는 것:

- 실행 전 작업 트리 확인 — 브랜치를 바꾸기 전에 `phases/` 밖에 커밋되지 않은 변경(미추적 파일 포함)이 있으면 목록을 보이고 멈춘다
- `feature/{ticket}` 브랜치 생성/checkout (형식은 `docs/GIT.md` 참조)
- 가드레일 주입 — CLAUDE.md + docs/*.md 내용을 매 step 프롬프트에 포함
- 컨텍스트 누적 — 완료된 step의 summary를 다음 step 프롬프트에 전달
- 자가 교정 — 실패 시 최대 3회 재시도하며, 이전 에러 메시지를 프롬프트에 피드백
- 완료 검증 — 세션이 `completed`를 적으면 `## 명령어`의 빌드 커맨드를 직접 돌려 exit 0일 때만 완료로 확정. 실패는 재시도 1회로 세고, 빌드 시간 초과(30분)는 재시도 없이 error. 세션 시간 초과(30분)도 세션 프로세스를 끝내고 재시도 없이 error
- 2단계 커밋 — 세션에는 커밋하지 말라고 지시하고, 빌드를 통과한 step만 코드 변경과 메타데이터(`phases/` 상태 파일)를 분리 커밋. error·blocked로 끝난 step은 `phases/` 상태 파일만 커밋하고(`step {N} {name} 실패 기록`·`step {N} {name} 중단 기록`), 빌드를 통과하지 않은 코드는 커밋하지 않고 작업 트리에 남긴다
- 세션 커밋 감지 — 시도마다 세션 앞뒤의 HEAD·브랜치를 비교한다. 세션이 커밋했거나 HEAD를 바꿨으면 빌드를 돌리지 않고 재시도 없이 error로 끝낸다. 세션이 만든 커밋은 되돌리지 않고 그대로 둔다. 세션이 브랜치를 바꿨으면 상태 파일·커밋에 기록하지 않고 돌아갈 `git switch` 명령을 안내한 뒤 멈춘다
- 판정 기준 변경 경고 — 세션 뒤 변경분(step 시작 HEAD 대비 작업 트리 전체)에서 판정 기준을 바꾸는 변경을 찾아 step의 `criteria_warnings`와 화면에 남긴다. 막지 않는다 — 완료 판정은 그대로다. 찾는 것: 테스트 파일 삭제·테스트 경로 밖 이동, 테스트에 새로 붙은 `@Disabled`·`@Ignore`, 빌드 파일에 새로 들어간 테스트 생략 설정, `CLAUDE.md`·`.claude/` 변경. 정규식 수준 관찰이라 오탐·누락이 있다
- 세션 권한 제한 — step 세션을 `--permission-mode acceptEdits --permission-prompts none`으로 띄운다. 프로젝트 폴더 안의 편집·파일 명령과 `./gradlew`·`./mvnw`(+ `allowed_tools`)만 통과하고, 그 밖에 승인이 필요한 호출(프로젝트 밖 쓰기, git 쓰기 등)은 묻지 않고 거부된다. 거부 내역은 step의 `permission_denials`와 화면에 남긴다. 막지 않는다 — 완료 판정은 그대로다. 세션이 `allowed_tools`를 고치면 세션 전 값으로 되돌리고 경고한다. Claude Code v2.1.259 이상이 필요하고, 그보다 낮으면 상태를 기록하지 않고 안내 뒤 멈춘다
- 타임스탬프 — started_at, completed_at, failed_at, blocked_at 자동 기록

빌드는 execute.py를 띄운 셸의 환경으로 돈다. `JAVA_HOME`처럼 빌드에 필요한 환경변수를 그 셸에 먼저 설정하라. 없으면 빌드가 시간 초과까지 매달릴 수 있다.

에러 복구:

- **error 발생 시**: 작업 트리에 남은 `phases/` 밖 변경(미추적 파일 포함, 재실행하면 execute.py가 목록을 보이고 멈춘다)을 커밋·stash·폐기 중 하나로 먼저 정리한다. 그다음 phase 브랜치에서 `phases/{ticket}/index.json`의 해당 step `status`를 `"pending"`으로 바꾸고 `error_message`를 삭제한 뒤 재실행한다.
- **blocked 발생 시**: `blocked_reason`에 적힌 사유를 해결하고 error 때와 같이 남은 변경을 정리한 뒤, phase 브랜치에서 `status`를 `"pending"`으로 바꾸고 `blocked_reason`을 삭제한 뒤 재실행한다.
- 남은 변경을 정리할 때 `phases/` 아래 파일은 치우지 마라. 이유: 아직 커밋되지 않은 `step{N}.md`가 `git stash -u`·`git clean`으로 사라지면 재실행이 step 파일을 찾지 못해 멈춘다. stash는 `git stash push -u -- <phases/ 밖 경로>`처럼 경로를 지정한다.
- **`error_message`가 「세션이 커밋함」으로 시작하는 error**: `error_message`의 `HEAD <이전 HEAD> → <세션 뒤 HEAD>`에서 이전 HEAD를 확인하고 `git log <이전 HEAD>..HEAD`로 세션이 만든 커밋을 본다. 그 커밋을 남길지 `git reset --soft <이전 HEAD>`로 풀지 정한다. 풀면 execute.py의 「실패 기록」 커밋도 함께 풀린다. 풀었으면 위 error 절차(남은 변경 정리 → `"pending"` → 재실행)로 이어간다.
- **「세션이 브랜치를 바꿈」을 출력하고 멈춘 경우**: execute.py는 상태 파일·커밋에 기록하지 않는다. 화면에 안내된 `git switch …` 명령으로 돌아가 남은 변경을 정리한 뒤 재실행한다. 돌아온 뒤 해당 step이 `error`나 `blocked`로 적혀 있으면(세션이 직접 적은 것) 사유를 확인하고 `"pending"`으로 바꾼 뒤 재실행한다.
- **`blocked_reason`이 step의 「멈출 조건」인 blocked**: 사유에 따라 먼저 바로잡는다 — 범위가 모자랐으면 step 파일의 「범위」에 경로를 더하고, 지시가 코드와 달랐으면 「작업」이나 「Acceptance Criteria」를 고치고, 인증·설정이 없었으면 그것을 갖춘다. 범위·지시가 사유인데 step 파일을 그대로 두고 재실행하면 같은 사유로 다시 멈춘다. 그다음 blocked 절차로 이어간다.
- **`blocked_reason`이 권한 거부인 blocked**: step의 `permission_denials`에서 거부된 명령을 확인한다. 그 명령이 step에 꼭 필요하면 `allowed_tools`에 규칙을 더하거나 사람이 직접 실행하고, 필요 없으면 step 지시를 고친다. 그다음 blocked 절차로 이어간다.
- **`status`를 직접 `"completed"`로 바꾼 경우**: `completed_at`이 없는 `completed`는 검증 전으로 보고 다시 실행한다.
- `criteria_warnings`가 있는 step은 완료여도 사람이 확인한다. 이유: 경고는 완료를 막지 않는다.
