이 프로젝트의 변경 사항을 리뷰하라.

먼저 다음 문서들을 읽어라:
- `/CLAUDE.md`
- `/docs/ARCHITECTURE.md`
- `/docs/ADR.md`
- `/docs/API_GUIDE.md`
- `/docs/STACK_PROFILE.md` (있는 경우)

그런 다음 변경된 파일들을 확인하고, 아래 체크리스트로 검증하라:

## 체크리스트

1. **아키텍처 준수**: ARCHITECTURE.md에 정의된 디렉토리 구조를 따르고 있는가?
2. **기술 스택 준수**: ADR에 정의된 기술 선택을 벗어나지 않았는가?
3. **테스트 존재**: 새로운 기능에 대한 테스트가 작성되어 있는가?
4. **CRITICAL 규칙**: CLAUDE.md의 CRITICAL 규칙을 위반하지 않았는가?
5. **빌드 가능**: `.claude/harness.json`의 `commands.build`에 적힌 빌드 커맨드가 에러 없이 통과하는가?
6. **트랜잭션 경계**: `@Transactional`이 올바른 레이어(Service/UseCase/ApplicationService)에 적용됐는가? Controller에 직접 선언되지 않았는가?
7. **N+1 쿼리**: JPA면 `fetch join`/`@EntityGraph`를 썼는가, MyBatis면 루프 안에서 단건 조회를 반복하지 않는가?
8. **DTO 분리**: 영속성 모델(`@Entity`·매퍼 결과 객체)이 `@RestController` 응답으로 직접 노출되지 않았는가?
9. **예외 처리**: 도메인 예외가 `@ControllerAdvice`에서 API_GUIDE.md의 에러 포맷으로 일관되게 매핑되는가?
10. **중복 구현**: STACK_PROFILE.md가 있다면, 프레임워크가 이미 제공하는 기능을 다시 만들지 않았는가?

## 출력 형식

| 항목 | 결과 | 비고 |
|------|------|------|
| 아키텍처 준수 | ✅/❌ | {상세} |
| 기술 스택 준수 | ✅/❌ | {상세} |
| 테스트 존재 | ✅/❌ | {상세} |
| CRITICAL 규칙 | ✅/❌ | {상세} |
| 빌드 가능 | ✅/❌ | {상세} |
| 트랜잭션 경계 | ✅/❌ | {상세} |
| N+1 쿼리 | ✅/❌ | {상세} |
| DTO 분리 | ✅/❌ | {상세} |
| 예외 처리 | ✅/❌ | {상세} |
| 중복 구현 | ✅/❌ | {상세} |

위반 사항이 있으면 수정 방안을 구체적으로 제시하라.
