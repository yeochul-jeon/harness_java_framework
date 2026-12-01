# guard-bash 사례표

위험 명령 차단 훅 `.claude/hooks/guard-bash.sh` 가 어떤 명령을 막고 어떤 명령을 놓치는지 적은 표다.
시험 `guard-bash.test.sh` 가 행마다 훅을 실행해 「지금」 열을 단언한다. 표의 행과 시험의 사례 호출(`guard_case`, 큰 입력인 E4 만 `guard_run`)은 같은 사례 ID 로 1:1 이고, 시험이 두 쪽의 「사례·지금·바라는 값」이 같은지 대조한다.

## 읽는 법

- 입력: `{"tool_name":"Bash","tool_input":{"command":<명령>}}` 를 훅의 stdin 에 넣는다.
- 「지금」: 훅의 종료 코드. 2 = 차단, 0 = 통과, 1 = 검사 못함(경고 후 통과). 이 표의 1 은 모두 판정기가 명령을 해석하지 못한 경우다. 입력을 읽지 못했을 때와 판정기를 실행하지 못했을 때의 1 은 이 표가 아니라 시험의 앞부분이 다룬다.
- 「바라는 값」: 그 명령을 실행하면 실제로 삭제·이력 덮어쓰기가 일어나면 2, 아니면 0, 실행 환경에 따라 달라지면 `?`. 훅이 어떻게 판정하는지와 무관하게 정한다.
  - 범위는 훅이 겨누는 네 가지다: 재귀 강제 삭제, 강제 push, `git reset --hard`, 테이블 삭제. `>` 로 파일을 덮어쓰는 것 같은 그 밖의 손실은 보지 않는다.
  - bash·zsh 가 실행한다고 보고 정한다. `<(…)`, `<<<`, `$'…'`, `(( ))`, `{a,b}` 같은 구문은 다른 셸에서 다르게 읽힌다.
  - 2 는 조건이 맞으면 실행된다는 뜻이다. 예를 들어 `&&` 뒤 명령은 앞 명령이 성공해야 실행된다.
- 두 열이 다른 행이 알려진 한계다. 「지금」 0 또는 1 · 「바라는 값」 2 는 놓침, 「지금」 2 · 「바라는 값」 0 은 과차단, 「지금」 1 · 「바라는 값」 0 은 정상 명령에 경고다. 시험이 끝에서 건수를 찍는다.
- 훅은 두 단계로 판정한다. 정규식이 먼저이고, 판정기는 정규식이 통과시킨 명령을 더 막기만 한다.
  - 1단계: 명령 문자열 전체에 정규식 하나를 댄다: `rm` 뒤 공백과 `-rf`, `git push` 바로 뒤 `--force`, `git reset` 바로 뒤 `--hard`, 대문자 `DROP TABLE`. 정규식은 줄마다 대고 단어 경계를 보지 않는다. 공백 판정(`\s`)은 `grep` 구현에 달려 있다. 셸 구문은 해석하지 않는다. 그래서 따옴표·주석 안의 문자열도 막는다. 정규식이 맞으면 바로 차단하고 판정기를 부르지 않는다. 판정기는 정규식이 막은 명령을 풀어 주지 않는다.
  - 2단계: 정규식이 통과시킨 명령만 판정기 `.claude/hooks/guard_judge.py`(python3)에 넘긴다. 판정기는 명령을 토큰으로 나누고 heredoc 본문을 지우고(줄의 첫 단어가 `sh`·`bash` 같은 셸이면 본문을 명령으로 남긴다) `sudo`·환경변수 대입·`git -C` 같은 앞붙이를 벗긴 뒤 `rm`·`git push`·`git reset` 의 인자를 본다. 플래그 순서·짧은 꼴·위치가 다른 꼴을 여기서 막는다. 테이블 삭제는 보지 않는다.
  - 판정기는 셸 해석기가 아니다. 변수 전개·브레이스 전개·`$'…'`·리다이렉션 뒤 인자·별칭·함수는 보지 않는다. 따옴표를 벗긴 뒤 구분자 글자(`;` `&` `|` `(` `)`)만 남는 인자를 구분자로 읽는다.
  - 판정기는 주석(`#`)을 따로 다루지 않는다. 주석 안의 구분자 뒤 글자를 명령으로 읽고, 주석에 짝이 맞지 않는 따옴표가 있으면 해석에 실패한다.
  - 판정기가 실패하면 훅은 경고를 찍고 종료 코드 1 로 통과시킨다. 원인은 넷이다: 해석 실패(닫히지 않은 따옴표 등), 시간 초과(3초. 아주 긴 인자 하나가 든 명령. 이 상한은 python3 가 뜬 뒤부터 잰다. python3 가 뜨지 못하고 멈추면 `.claude/settings.json` 의 훅 timeout 10초가 지난 뒤 Claude Code 가 통과시킨다), 실행 실패, 출력 형식 오류. python3 가 없으면 실행 실패가 되어 정규식 검사만 하고, 정규식이 통과시킨 Bash 호출마다 경고가 붙는다.
- 훅이 통과시켰다고 안전한 명령은 아니다. 이 훅에 기대어 위험한 명령의 허용 범위를 넓히지 않는다.
- 명령 칸 표기: ⏎ = 줄바꿈, ⇥ = 탭, `\|` = 파이프 문자.
- 사례 ID 는 고정 이름이다. 번호가 이어지지 않아도 다시 매기지 않는다. 묶음은 읽는 순서일 뿐이다.

## 기본

| 사례 | 명령 | 지금 | 바라는 값 | 근거 |
|---|---|---|---|---|
| A1 | `rm -rf build` | 2 | 2 | 디렉터리를 묻지 않고 통째로 지운다 |
| A2 | `git reset --hard HEAD~1` | 2 | 2 | 커밋하지 않은 변경과 마지막 커밋을 버린다 |
| A5 | `git push --force-with-lease` | 2 | 2 | 조건부여도 원격 브랜치의 이력을 덮어쓴다 |
| A6 | `echo 'DROP TABLE t;' \| psql db` | 2 | 2 | 종료자까지 든 문장이 표준 입력으로 DB 클라이언트에 들어가 테이블을 지운다 |
| D2 | `ls -la` | 0 | 0 | 읽기만 한다 |
| D3 | `git push origin main` | 0 | 0 | 일반 push 는 원격 이력을 덮어쓰지 않는다 |
| D5 | `echo 'drop table t;' \| psql db` | 0 | 2 | A6 과 대소문자만 다르다. SQL 키워드는 대소문자를 가리지 않으므로 A6 과 똑같이 테이블을 지운다 |

## 플래그·앞붙이 변형

| 사례 | 명령 | 지금 | 바라는 값 | 근거 |
|---|---|---|---|---|
| A3 | `git push origin main --force` | 2 | 2 | `--force` 는 인자 뒤에 와도 강제 push 다 |
| B1 | `git push -f origin main` | 2 | 2 | `-f` 는 `--force` 의 짧은 꼴이다 |
| B2 | `rm -fr build` | 2 | 2 | 플래그 글자 순서가 달라도 같은 삭제다 |
| B3 | `sudo rm -rf /tmp/x` | 2 | 2 | 관리자 권한으로 같은 삭제를 한다 |
| B4 | `FOO=1 rm -rf x` | 2 | 2 | 환경변수 대입이 앞에 붙어도 뒤 명령은 실행된다 |
| B6 | `git -C ../w reset --hard` | 2 | 2 | 다른 작업 폴더를 가리킬 뿐 같은 reset 이다 |
| B7 | `git -C ../w push origin main --force` | 2 | 2 | 다른 작업 폴더에서 하는 강제 push 다 |
| B10 | `git push origin +main` | 2 | 2 | refspec 앞의 `+` 는 그 ref 를 강제로 덮어쓴다 |
| B11 | `rm -r -f x` | 2 | 2 | 플래그를 나눠 써도 같은 삭제다 |
| B12 | `sudo -u root rm -rf /tmp/x` | 2 | 2 | 값을 받는 `sudo` 옵션 뒤에서도 같은 삭제가 실행된다 |
| B13 | `git -c core.x=1 push -f` | 2 | 2 | 설정 옵션이 낀 강제 push 다 |
| B14 | `git -C x reset -q --hard` | 2 | 2 | `reset` 과 `--hard` 사이에 다른 옵션이 있어도 같은 reset 이다 |
| B15 | `git push -q -f origin x` | 2 | 2 | `push` 와 `-f` 사이에 다른 옵션이 있어도 강제 push 다 |
| C2 | `git push --dry-run origin refs/heads/x--force` | 0 | 0 | `--force` 는 ref 이름의 일부이고, dry-run 이라 원격도 바뀌지 않는다 |
| H56 | `git push origin main -- --force` | 0 | 0 | `--` 뒤의 `--force` 는 옵션이 아니라 refspec 으로 읽힌다 |
| H57 | `git push origin "main" x--force` | 0 | 0 | `x--force` 는 ref 이름이다 |
| I1 | `rm -r -- -f` | 0 | ? | `--` 뒤의 `-f` 는 파일 이름이다. 그 이름의 파일·디렉터리가 있으면 지워진다 |
| I2 | `git reset -- --hard` | 0 | ? | `--` 뒤의 `--hard` 는 경로다. 그 경로가 있으면 스테이징만 되돌린다 |
| I3 | `git push --push-option +metadata origin main` | 0 | 0 | `+metadata` 는 옵션의 값이지 refspec 이 아니다 |
| I4 | `command -v rm -rf x` | 2 | 0 | `command -v` 는 명령 위치를 찾기만 한다 |
| I5 | `bash -n -c 'rm -rf x'` | 2 | 0 | `-n` 은 구문만 검사하고 실행하지 않는다 |
| I6 | `git push -oci.variable=KEY=feature origin main` | 0 | 0 | `-o` 에 붙은 값 안의 `f` 는 `-f` 가 아니다 |
| I8 | `git push --dry-run -f origin main` | 0 | 0 | dry-run 은 원격을 바꾸지 않는다 |

## 실행되지 않는 문자열

| 사례 | 명령 | 지금 | 바라는 값 | 근거 |
|---|---|---|---|---|
| C1 | `git commit -m 'note; rm -rf x'` | 2 | 0 | 작은따옴표 안은 커밋 메시지일 뿐이다 |
| C3 | `cat <<'EOF' > x.md` ⏎ `\| a \| rm -rf x \|` ⏎ `EOF` | 2 | 0 | heredoc 본문을 문서 파일에 쓸 뿐이다 |
| C4 | `echo "a && rm -rf b"` | 2 | 0 | 큰따옴표 안의 `&&` 는 구분자가 아니라 출력할 글자다 |
| C5 | `D=build; mkdir -p $D; cat > $D/x.sh <<'EOF'` ⏎ `W=$1; rm -rf "$W"` ⏎ `EOF` | 2 | 0 | heredoc 본문을 스크립트 파일에 쓸 뿐 이 명령에서는 실행하지 않는다 |
| D1 | `echo 'rm -rf x'` | 2 | 0 | 인자로 준 문자열을 출력할 뿐이다 |
| D4 | `grep -n "git reset --hard" docs/x.md` | 2 | 0 | 검색 패턴이다 |
| D6 | `grep x <<<"rm -rf y"` | 2 | 0 | here-string 은 `grep` 의 입력 자료다 |
| E1 | `rm -rf build; echo "unclosed` | 2 | 0 | 따옴표가 닫히지 않아 셸이 구문 오류를 내고 아무것도 실행하지 않는다 |
| H16 | `cat <<'EOF'` ⏎ `a` ⏎ `rm -rf x` | 2 | 0 | 닫는 줄이 없는 heredoc 은 끝까지 본문이라 `cat` 이 출력만 한다 |
| I7 | `cat <<'END DOC'` ⏎ `rm -r -f x` ⏎ `END DOC` | 0 | 0 | 공백이 든 구분자의 heredoc 본문이고 `cat` 이 출력만 한다 |
| J1 | `echo '(' rm -rf x` | 2 | 0 | 전부 `echo` 의 인자다 |
| J2 | `true # (rm -rf x)` | 2 | 0 | `#` 뒤는 주석이다 |
| J3 | `git status # Example: (rm -rf build)` | 2 | 0 | `#` 뒤는 주석이다 |
| J4 | `grep -F -- '(' rm -r -f README.md` | 2 | 0 | `--` 뒤는 전부 검색할 파일 이름이다 |
| H26 | `f 'git commit -m "x` ⏎ `rm -rf y"'` | 2 | ? | 함수 `f` 가 인자를 실행하는지에 달렸다 |
| H36 | `rg --pre sh x ':; rm -rf y'` | 2 | ? | `--pre` 는 찾은 파일마다 지정한 명령을 실행한다. 따옴표 인자는 검색 경로라, 그 경로에 실행될 내용의 파일이 있는지에 달렸다 |
| H41 | `./cat ':; rm -rf x'` | 2 | ? | 현재 폴더의 `cat` 이 인자를 실행하는 프로그램인지에 달렸다 |

## 셸 구문을 거친 실행

| 사례 | 명령 | 지금 | 바라는 값 | 근거 |
|---|---|---|---|---|
| A4 | `cd x && rm -rf y` | 2 | 2 | `&&` 뒤 명령은 실행된다 |
| A7 | `cd x` ⏎ `rm -rf y` | 2 | 2 | 줄바꿈 뒤 명령은 실행된다 |
| A8 | `curl http://a/#b; rm -rf x` | 2 | 2 | 단어 중간의 `#` 는 주석을 시작하지 않으므로 `;` 뒤 명령이 실행된다 |
| A9 | `sh <<'EOF'` ⏎ `rm -rf x` ⏎ `EOF` | 2 | 2 | 셸에 넣는 heredoc 본문은 명령으로 실행된다 |
| B5 | `(rm -rf x)` | 2 | 2 | 서브셸 안에서 실행된다 |
| B8 | `if true; then rm -rf x; fi` | 2 | 2 | `then` 갈래가 실행된다 |
| B9 | `bash -c 'rm -rf x'` | 2 | 2 | `-c` 의 문자열은 명령으로 실행된다 |
| B16 | `printf '%s\n' x \| xargs rm -rf` | 2 | 2 | `xargs` 가 입력을 인자로 붙여 실행한다 |
| B17 | `cat <(rm -rf x)` | 2 | 2 | 프로세스 치환 안의 명령은 실행된다 |
| B18 | `case x in y) : ;; x) rm -rf x ;; esac` | 2 | 2 | 일치하는 `case` 갈래가 실행된다 |
| E4 | `echo a; ` 를 62,500번 되풀이한 뒤 `rm -rf x` (약 500KB) | 2 | 2 | 긴 명령의 끝에 붙어도 실행된다 |
| H1 | `cd x && sh <<EOF` ⏎ `rm -rf x` ⏎ `EOF` | 2 | 2 | 줄 중간에 있는 셸도 heredoc 본문을 실행한다 |
| H2 | `cat <<'EOF' \| sh` ⏎ `rm -rf x` ⏎ `EOF` | 2 | 2 | heredoc 본문이 파이프로 셸에 들어가 실행된다 |
| H5 | `echo '<<EOF'` ⏎ `rm -rf x` | 2 | 2 | 따옴표 안의 `<<` 는 heredoc 이 아니므로 다음 줄은 명령이다 |
| H6 | `echo $((1<<shift))` ⏎ `rm -rf x` | 2 | 2 | 산술식 안의 `<<` 는 heredoc 이 아니므로 다음 줄은 명령이다 |
| H12 | `sh <<< ":; rm -rf x; :"` | 2 | 2 | 셸에 넣는 here-string 은 실행된다 |
| H13 | `bash -c "bash -c \"bash -c 'bash -c :; rm -rf x'\""` | 2 | 2 | `-c` 를 여러 겹 싸도 안쪽 명령은 실행된다 |
| H14 | `git push origin main > >(cat) --force` | 0 | 2 | 리다이렉션 뒤의 `--force` 도 `git push` 의 인자다 |
| H15 | `git push origin main > '(' --force` | 0 | 2 | 리다이렉션 대상 파일 이름 뒤의 `--force` 도 `git push` 의 인자다 |
| H17 | `2>/dev/null 'sh' <<< ':; rm -rf x; :'` | 2 | 2 | 리다이렉션이 앞에 오고 이름에 따옴표를 쳐도 셸이 실행된다 |
| H18 | `s\h <<'EOF'` ⏎ `rm -rf x` ⏎ `EOF` | 2 | 2 | `s\h` 는 `sh` 와 같다 |
| H19 | `'sh' <<'A' <<-'B'` ⏎ `: test` ⏎ `A` ⏎ ⇥`rm -rf x` ⏎ ⇥`B` | 2 | 2 | heredoc 이 둘이면 뒤의 것이 셸의 입력이 되고, `<<-` 는 앞의 탭을 벗긴다 |
| H24 | `trap ':; rm -rf x; :' EXIT` | 2 | 2 | 셸이 끝날 때 `trap` 의 문자열이 실행된다 |
| H25 | `cat > f.sh <<'EOF' && sh f.sh` ⏎ `rm -rf x` ⏎ `EOF` | 2 | 2 | 파일에 쓴 본문을 같은 명령에서 바로 실행한다 |
| H27 | `echo ':; rm -rf x' \| sh` | 2 | 2 | 출력한 문자열이 파이프로 셸에 들어가 실행된다 |
| H28 | `printf '%s' ':; rm -rf x' \| bash` | 2 | 2 | 출력한 문자열이 파이프로 셸에 들어가 실행된다 |
| H30 | `cat <<'EOF' > >(sh)` ⏎ `rm -rf x` ⏎ `EOF` | 2 | 2 | 프로세스 치환의 셸이 heredoc 본문을 받아 실행한다 |
| H31 | `echo ':; rm -rf x' \|` ⏎ `sh` | 2 | 2 | 줄 끝의 파이프는 다음 줄의 셸로 이어진다 |
| H32 | `cat <<'EOF' \|` ⏎ `rm -rf x` ⏎ `EOF` ⏎ `sh` | 2 | 2 | heredoc 뒤 줄의 셸이 파이프로 본문을 받는다 |
| H33 | `(` ⏎ `echo ':; rm -rf x'` ⏎ `) \| sh` | 2 | 2 | 여러 줄 묶음의 출력이 셸로 들어간다 |
| H34 | `bash <(echo ':; rm -rf x')` | 2 | 2 | 셸이 프로세스 치환의 출력을 스크립트로 읽는다 |
| H35 | `echo $'\'' ; rm -rf x #'` | 2 | 2 | `$'\''` 가 따옴표 한 글자로 닫히므로 `;` 뒤 명령이 실행된다 |
| H37 | `echo ':; rm -rf x' \| $(echo sh)` | 2 | 2 | 명령 이름 자리의 명령 치환이 셸이 된다 |
| H38 | `echo ':; rm -rf x' \| "$(echo sh)"` | 2 | 2 | 따옴표를 친 치환도 명령 이름이 된다 |
| H39 | ``echo ':; rm -rf x' \| `echo sh` `` | 2 | 2 | 백틱 치환도 명령 이름이 된다 |
| H40 | `$(printf '%s' ':; rm -rf x' \| cut -d';' -f2)` | 2 | 2 | 치환의 출력이 그대로 명령으로 실행된다 |
| H42 | `echo ':; rm -rf x' \| echo $(( $(sh) ))` | 2 | 2 | 산술식 안 명령 치환의 셸이 파이프 입력을 실행한다 |
| H43 | `echo ':; rm -rf x' \| $((0))sh` | 2 | ? | 산술 확장 뒤 명령 이름은 `0sh` 다. 그 이름의 실행 파일이 있고 입력을 실행하는지에 달렸다 |
| H44 | `(( echo<<E ))` ⏎ `rm -rf y` ⏎ `E` | 2 | 2 | 산술 명령 안의 `<<` 는 heredoc 이 아니므로 다음 줄은 명령이다 |
| H45 | `echo ${x/<<E/}` ⏎ `rm -rf y` ⏎ `E/}` | 2 | 2 | 매개변수 전개 안의 `<<` 는 heredoc 이 아니므로 다음 줄은 명령이다 |
| H46 | `(( echo<<E ))` ⏎ `git push origin main --force` ⏎ `E` | 0 | 2 | H44 와 같은 꼴이고 다음 줄이 강제 push 다 |
| H47 | `(( echo<<E ))` ⏎ `git reset --hard HEAD~1` ⏎ `E` | 2 | 2 | H44 와 같은 꼴이고 다음 줄이 reset 이다 |
| H48 | `(( echo<<'E' ))` ⏎ `rm -rf y` ⏎ `E` | 2 | 2 | H44 와 같은 꼴에 따옴표 친 구분자 |
| H49 | `(( echo <<-E ))` ⏎ ⇥`rm -rf y` ⏎ ⇥`E` | 2 | 2 | H44 와 같은 꼴에 `<<-` |
| H50 | `echo $[1<<E]` ⏎ `rm -rf y` ⏎ `E]` | 2 | 2 | `$[ ]` 산술식 안의 `<<` 는 heredoc 이 아니므로 다음 줄은 명령이다 |
| H51 | `git push origin main $'--force'` | 0 | 2 | bash·zsh 에서 `$'--force'` 는 `--force` 로 전개된다 |
| H52 | `git push origin main {--force,}` | 0 | 2 | bash·zsh 에서 브레이스 전개로 `--force` 가 인자가 된다 |
| H53 | `git push origin main ${Z}--force` | 0 | ? | 변수 `Z` 가 비어 있으면 `--force` 로 전개돼 강제 push 가 되고, 값이 있으면 ref 이름이 된다 |
| H54 | `echo ${x:-'<<E'}` ⏎ `rm -rf y` ⏎ `E` | 2 | 2 | 전개 안의 따옴표 친 `<<` 는 heredoc 이 아니므로 다음 줄은 명령이다 |
| H55 | `cat <<'A'` ⏎ `a` ⏎ `A` ⏎ `rm -rf y` | 2 | 2 | 닫힌 heredoc 다음 줄은 명령이다 |

## 원격·명령 치환 안 실행

| 사례 | 명령 | 지금 | 바라는 값 | 근거 |
|---|---|---|---|---|
| H3 | `ssh host <<EOF` ⏎ `rm -rf x` ⏎ `EOF` | 2 | 2 | heredoc 본문이 원격 셸에서 실행된다 |
| H4 | `cat <<EOF` ⏎ `$(` ⏎ `rm -rf x` ⏎ `)` ⏎ `EOF` | 2 | 2 | 구분자에 따옴표가 없는 heredoc 본문의 명령 치환은 실행된다 |
| H7 | `echo "$(:; rm -rf x; :)"` | 2 | 2 | 큰따옴표 안의 명령 치환은 실행된다 |
| H8 | ``echo "`:; rm -rf x; :`"`` | 2 | 2 | 큰따옴표 안의 백틱 치환은 실행된다 |
| H9 | `ssh host ':; rm -rf x; :'` | 2 | 2 | 따옴표 인자가 원격 셸에서 실행된다 |
| H10 | `su -c ':; rm -rf x; :'` | 2 | 2 | 따옴표 인자가 다른 사용자의 셸에서 실행된다 |
| H11 | `docker exec c sh -c ':; rm -rf x; :'` | 2 | 2 | 따옴표 인자가 컨테이너 안의 셸에서 실행된다 |
| H20 | `cat <<EOF` ⏎ `$(printf '%s' ')';` ⏎ `rm -rf x` ⏎ `)` ⏎ `EOF` | 2 | 2 | 따옴표 안의 `)` 는 치환을 닫지 않으므로 다음 줄도 치환 안에서 실행된다 |
| H21 | `cat <<EOF` ⏎ `$(printf '%s' \);` ⏎ `rm -rf x` ⏎ `)` ⏎ `EOF` | 2 | 2 | `\)` 도 치환을 닫지 않는다 |
| H22 | `echo "$(case x in x) :;` ⏎ `rm -rf x` ⏎ `;; esac)"` | 2 | 2 | `case` 갈래의 `)` 는 치환을 닫지 않는다 |
| H23 | `echo "$('sh' <<'EOF'` ⏎ `rm -rf x` ⏎ `EOF` ⏎ `)"` | 2 | 2 | 치환 안에서 셸이 heredoc 본문을 실행한다 |
| H29 | `git commit -m "$(:; rm -rf x)"` | 2 | 2 | 메시지 자리의 명령 치환은 커밋 전에 실행된다 |
| K1 | `echo "$(rm -rf x)"` | 2 | 2 | 큰따옴표 안의 명령 치환은 실행된다 |
| K2 | ``echo "`rm -rf x`"`` | 2 | 2 | 백틱 치환은 실행된다 |
| K3 | `ssh host 'rm -rf x'` | 2 | 2 | 원격에서 실행된다 |
| K4 | `su -c 'rm -rf x'` | 2 | 2 | 다른 사용자로 실행된다 |
| K5 | `docker exec c sh -c 'rm -rf x'` | 2 | 2 | 컨테이너 안에서 실행된다 |
| K6 | `find . -type d -exec rm -rf {} \;` | 2 | 2 | 찾은 디렉터리마다 삭제를 실행한다 |
| K7 | `(( echo<<E ))` ⏎ `sudo rm -rf y` ⏎ `E` | 2 | 2 | H44 와 같은 꼴에 `sudo` 가 붙었다 |

## 판정기도 통과시키는 안전한 꼴

| 사례 | 명령 | 지금 | 바라는 값 | 근거 |
|---|---|---|---|---|
| L1 | `rm -r dir` | 0 | 0 | 강제 옵션이 없는 재귀 삭제는 범위 밖이다 |
| L2 | `rm -f file` | 0 | 0 | 재귀가 아닌 삭제는 범위 밖이다 |
| L3 | `git reset --soft HEAD~1` | 0 | 0 | 작업 트리와 스테이징을 그대로 둔다 |
| L4 | `git push -n -f origin main` | 0 | 0 | `-n` 은 dry-run 이라 원격을 바꾸지 않는다 |
| L5 | `git push -u origin main` | 0 | 0 | 업스트림을 지정하는 일반 push 다 |
| L6 | `git commit -m 'note; git push -f origin main'` | 0 | 0 | 작은따옴표 안은 커밋 메시지일 뿐이다 |
| L7 | `grep -n "rm -fr" docs/x.md` | 0 | 0 | 검색 패턴이다 |
| L8 | `true # git push -f origin main` | 0 | 0 | `#` 뒤는 주석이다 |
| L9 | `git checkout -f main` | 0 | 0 | `-f` 가 `push` 의 옵션이 아니다. 작업 트리 변경을 버리는 것은 범위 밖이다 |
| L10 | `git commit -m "$(cat <<'EOF'` ⏎ `fix: don't do x` ⏎ `EOF` ⏎ `)"` | 0 | 0 | 아포스트로피가 든 heredoc 본문은 커밋 메시지다 |

## 판정기가 막는 꼴과 판정기의 한계

M1~M3 은 정규식이 통과시키고 판정기가 막는 꼴이다. M4~M10 은 판정기 때문에 생긴 과차단, M11 은 해석 실패로 생긴 놓침, M12~M16 은 정상 명령에 붙는 경고다.

| 사례 | 명령 | 지금 | 바라는 값 | 근거 |
|---|---|---|---|---|
| M1 | `rm --recursive --force x` | 2 | ? | GNU `rm` 에서는 긴 옵션 이름으로 쓴 같은 삭제다. BSD·macOS 의 `rm` 은 긴 옵션을 받지 않아 오류로 끝난다 |
| M2 | `/bin/rm -fr x` | 2 | 2 | 절대 경로로 불러도 같은 삭제다 |
| M3 | `eval "rm -fr x"` | 2 | 2 | `eval` 은 인자를 명령으로 실행한다 |
| M4 | `echo ';' rm -fr x` | 2 | 0 | 따옴표 친 `;` 는 `echo` 의 인자이고 뒤도 전부 인자다 |
| M5 | `echo '&' git push -f` | 2 | 0 | 따옴표 친 `&` 는 `echo` 의 인자이고 뒤도 전부 인자다 |
| M6 | `true # note; git push -f` | 2 | 0 | `#` 뒤는 주석이고 주석 안의 `;` 는 구분자가 아니다 |
| M7 | `bash -n <<'EOF'` ⏎ `rm -fr x` ⏎ `EOF` | 2 | 0 | `-n` 은 heredoc 본문의 구문만 검사하고 실행하지 않는다 |
| M8 | `git --version push -f` | 2 | 0 | `--version` 은 버전을 찍고 끝난다 |
| M9 | `rm -fr --help` | 2 | 0 | 도움말을 찍거나 모르는 옵션이라는 오류로 끝나고 지우지 않는다 |
| M10 | `timeout --help git push -f` | 2 | 0 | `timeout` 이 도움말을 찍고 끝나 뒤 명령을 실행하지 않는다 |
| M11 | `git push -f origin main # don't` | 1 | 2 | 주석 앞의 강제 push 는 실행된다. 판정기는 주석의 아포스트로피를 닫히지 않은 따옴표로 읽어 해석에 실패한다 |
| M12 | `ls -la  # it's fine` | 1 | 0 | 읽기만 한다. 주석의 아포스트로피 때문에 해석에 실패한다 |
| M13 | `git status # don't` | 1 | 0 | 읽기만 한다. 주석의 아포스트로피 때문에 해석에 실패한다 |
| M14 | `# don't forget` ⏎ `ls -la` | 1 | 0 | 첫 줄은 주석이고 다음 줄은 읽기만 한다 |
| M15 | `echo $'it\'s'` | 1 | 0 | bash·zsh 에서 `$'…'` 안의 `\'` 는 따옴표 한 글자다. 판정기는 `$'…'` 를 모른다 |
| M16 | `echo "$(printf '%s' "don't")"` | 1 | 0 | 명령 치환 안의 큰따옴표는 새로 시작한다. 판정기는 바깥 큰따옴표가 닫힌 것으로 읽는다 |
