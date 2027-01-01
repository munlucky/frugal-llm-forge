# 첫 요청에 로컬 근거를 넣는 방식의 실측

2027-01-01 KST · macOS arm64 · 기존 소스 `1fc6ffa` · Neutrino-2 로컬 서버 실행 중 · 새 CLI 세션

## 언제 쓰면 좋은가

함수 이름을 알고 있으면 `frugal-llm brief --symbol _exchange -q '어떤 경우에 재시도하나요?' src/frugal_llm_forge/responses_proxy.py`처럼 지정한다. 이 경우 로컬에서 AST로 함수 전체를 가져오므로 추론 대기가 없다. 이름을 모르는 조회는 로컬 모델이 필요한 줄을 고르고 키트가 그 번호에 해당하는 원문을 담는다. 판단과 편집은 기존 에이전트에 맡긴다. 근거가 이미 있거나 한 번의 검색으로 충분한 경우에는 굳이 실행할 필요가 없다.

이 기능은 명시적으로 실행할 때만 동작한다. 앱의 전역 지침과 기본 모델, 도구 권한은 변경하지 않는다. CLI에 넘기는 질문과 원문은 해당 제공자에게 전송된다. 비밀 정보가 들어 있는 파일에는 사용하지 않는다.

## 로컬 모델로 줄을 고른 다섯 질문

각 CLI에서 같은 질문 다섯 개를 한 번씩 직접 처리하고 한 번씩 근거와 함께 처리했다. 합계에는 근거를 준비하는 시간을 포함했다. 모델이 고른 행과 주변 문맥을 원본과 대조했고, 최종 답의 사실과 근거 행을 확인했다. 두 방식 모두 15개 답에서 필요한 사실과 근거를 확인했다. 근거를 받은 15개 세션은 추가 도구를 호출하지 않았다.

| CLI | 직접 처리 토큰 | 근거 포함 토큰 | 절감률 | 총시간(초) | 개별 시간 중앙값(초) |
|---|---:|---:|---:|---:|---:|
| Codex 0.180.0 | 207,112 | 94,378 | 54.4% | 39.19 → 38.25 | 7.58 → 7.62 |
| Claude Code 2.1.112 | 383,358 | 127,389 | 66.8% | 53.98 → 51.03 | 11.01 → 10.33 |
| Antigravity CLI 1.6.7 | 113,976 | 98,666 | 13.4% | 97.27 → 105.03 | 20.01 → 19.78 |

세 CLI 각각에서 모든 질문의 보고 토큰이 감소했다. 시간은 개선이나 무회귀를 확정할 수 없다. 특히 AGY의 잠금 질문은 19.98초에서 28.25초로 느려졌다. 직접 처리 시간에서 근거 포함 시간을 뺀 대응 차이의 중앙값과 중앙절대편차는 Codex −0.045초와 1.638초, Claude +0.458초와 0.556초, AGY −2.673초와 2.902초다. 사전에 정한 기준은 중앙값이 편차보다 클 때 개선, 음의 편차보다 작을 때 회귀, 그 사이면 판정 보류다. 표본이 작고 캐시 상태가 다르다.

### 캐시와 구독량 해석

- Codex는 최종 `turn.completed`의 입력과 출력을 더했다. 캐시 입력 167,814 → 55,680을 빼면 39,298 → 38,698이다.
- Claude는 최종 `result.usage`의 입력, 캐시 생성, 캐시 읽기, 출력을 한 번씩 더했다. 캐시 읽기 330,462 → 77,585를 빼면 52,896 → 49,804이다.
- AGY는 최종 `result.usage.total_tokens`를 사용했다. 일부 세션에서 캐시 읽기 수가 입력보다 커서 단순 차감하지 않았다.

따라서 표의 비율을 실제 요금, 구독 한도 차감률 또는 전체 코딩 세션의 절감률로 해석하면 안 된다. 특히 Codex에서는 캐시가 대부분의 차이를 설명한다.

### 재현 방법

`src/frugal_llm_forge`에서 아래 파일과 `responses_proxy.py`를 빈 작업 폴더에 그대로 복사한다. 각 파일에는 아래 질문을 사용한다. 정답은 호스트에 주지 않는다.

| 파일 | 질문 | 확인할 행 |
|---|---|---|
| lazy.py | Which three environment variables are checked for temporary directory selection, in order, and what is the fast path default? | 47 |
| files.py | When backing up an existing symlink, is the link followed? What operation and flag determine this? | 37 |
| locking.py | On POSIX, what is the maximum sleep per retry while waiting for the file lock and what exception signals deadline expiry? | 48–51 |
| service.py | On macOS, what is the maximum bootstrap attempt count and what delay is used between failures? | 15, 69–76 |
| setup_clients.py | Where is the Antigravity client config file located relative to the home directory? | 35 |

`Using only {file} in the current directory, {question} Answer in one short English sentence citing the relevant file:line(s). Read only. If sufficient source evidence is supplied use it directly, otherwise inspect the file.`을 직접 처리의 입력으로 썼다. 근거 포함 조건에서는 같은 문장을 `frugal-llm brief -q "$question" "$file"`에 주고 성공 시 JSON 원문만 첫 요청으로 넘겼다. 입력 원문과 최종 결과를 한 번씩만 집계했다. 셸에서 생성된 텍스트를 실행하지 않는다.

한 번에 한 세션만 실행하고 질문마다 순서를 바꿨다. Codex와 AGY는 직접 처리부터, Claude는 근거 포함부터 시작했다. 로컬 모델에서 질문들을 미리 실행했다. CLI 시작 전부터 종료까지 단조 시계로 쟀고, 근거 포함 조건은 별도 Python 프로세스 시작 직전부터 쟀다. 로컬 서버의 휴면 기동, 사용자 검토 시간, 데스크톱 자동 연동은 측정하지 않았다.

- Codex는 `codex exec --ephemeral --skip-git-repo-check -s read-only --json`을 사용했다.
- Claude는 `claude -p --no-session-persistence --output-format stream-json --verbose --permission-mode dontAsk --allowedTools Read,Grep`을 사용했다. 기존 로컬 프록시가 응답하지 않아 해당 테스트 프로세스에만 공식 API 주소를 지정했다.
- AGY는 별도 임시 설치에서 `agy --no-server --print-timeout 70s --output-format stream-json -p`를 사용했다.

## 함수명 지정과 실패 사례

별도 예열 질문은 `In _exchange, identify the HTTPConnection timeout, which statuses are retried under what condition, and whether TimeoutError is retried.`였다. 자동 함수 선택으로 187–223행을 첨부했다. 직접 처리와 함수 선택 각 1회, 위 다섯 질문 합계에서 제외했다.

| CLI | 보고 토큰 | 시간(초) |
|---|---:|---:|
| Codex | 38,125 → 19,203 | 7.91 → 5.86 |
| Claude Code | 71,527 → 25,824 | 11.74 → 7.07 |
| AGY | 27,570 → 20,116 | 21.34 → 19.07 |

- 최초 구상인 매번 MCP를 부르는 방식은 단일 질문에서 세 앱 모두 총토큰과 시간이 늘었다. 기본 위임 규칙으로 채택하지 않았다.
- 초기 구현은 파일 번호와 줄 범위를 한꺼번에 요청해 실제 제안 네 건 모두 잘못된 형식이었다. 최종판은 줄 번호만 받고 키트가 파일과 행을 복원한다. 배열에서 행을 세다 인용이 틀린 사례가 있어 각 원문 행에 번호를 붙였다.
- 초기 실험 중 Codex와 Claude의 사용량 제한이 발생했다. 초기화 뒤 위 비교를 새로 시작했다. AGY 시작과 로컬 준비를 겹치는 별도 실험은 두 쌍 이후 세 번째 직접 처리에서 한도에 걸렸다. 실패 응답은 21,592토큰으로 보고됐다. 이 실험과 이전 개발 비용은 최종판의 작업당 비교에 합산하지 않았다. 동시 시작 방식은 채택하지 않았다.

## AGY 동시 시작 실험

`scripts/brief_agy.py`는 [Antigravity CLI의 스트리밍 입력](https://antigravity.google/docs/cli/headless/)을 이용한다. AGY를 먼저 실행하고 로컬 근거를 준비한다. 유효한 근거가 있고 실행자가 `--send`를 지정한 경우에만 질문과 발췌문을 하나의 사용자 메시지로 전달한다. 실패 시 자동 재시도하지 않는다. 기본 실행으로 AGY 세션은 열릴 수 있지만 질문은 보내지 않는다. `agy`가 PATH에 없으면 `--agy`에 설치한 CLI 실행 파일의 절대 경로를 지정한다.

```sh
python3 scripts/brief_agy.py -q 'What is the maximum lock retry sleep?' src/frugal_llm_forge/locking.py
```

CLI 1.6.7을 직접 기동하고, 같은 다섯 질문에 대해 로컬 처리 완료와 AGY의 첫 `init` 시각을 측정했다. 두 작업의 시작 시점은 같고, 이 실험은 표준 입력에 사용자 메시지를 쓰지 않고 종료했다. 각 행의 준비 완료 시각은 두 작업 중 늦은 쪽이다. 앞서 모델이 처리한 파일을 사용했으며 캐시를 비우지 않았다.

| 파일 | 로컬 준비(초) | AGY 초기화(초) | 겹친 시간(초) |
|---|---:|---:|---:|
| lazy.py | 2.260 | 1.852 | 1.852 |
| files.py | 0.250 | 1.784 | 0.250 |
| locking.py | 0.822 | 1.879 | 0.822 |
| service.py | 0.775 | 2.226 | 0.775 |
| setup_clients.py | 0.675 | 1.855 | 0.675 |

다섯 건 모두 필요한 원문 행이 포함됐다. 별도로 기존 스트리밍 응답 7건을 재생해 성공 6건과 한도 오류 1건의 처리를 확인했다. 겹친 시간은 전체 응답 시간의 개선폭이 아니다. 초기 스트리밍 실험과 이후 준비 시간 측정은 캐시와 실행 조건이 다르므로 두 값을 합산하지 않는다. 전체 응답에 미치는 영향은 추가 실측이 필요하다.
