# neutrino2-agent-kit

[English](README.md) · 한국어

Powered by Neutrino, Fermion Research

MCP 클라이언트에서 Neutrino-2로 파일 분석, Git 변경 검토, 패치 초안 작성과 질의응답을 수행합니다. 기존 어시스턴트에 stdio 워커를 추가하거나, 격리된 Codex 런처에서 Neutrino-2를 기본 모델로 사용할 수 있습니다.

## 소스에서 설치

Python 3.11 이상, [uv](https://docs.astral.sh/uv/), Git이 필요합니다. 저장소 루트에서 실행하세요.

```sh
uv tool install .
uv tool update-shell
```

새 터미널을 엽니다. GUI 클라이언트가 명령을 찾지 못하면 `uv tool dir --bin`으로 설치 폴더를 확인하고 출력 설정의 `neutrino2-mcp`를 실행 파일의 절대 경로로 바꾸세요.

```sh
neutrino2-kit --help
neutrino2-kit setup claude
neutrino2-kit status
neutrino2-kit doctor
```

`status`는 서버를 깨우지 않고 상태를 확인합니다. `doctor`는 Git과 Fermion 중 하나라도 찾지 못하면 0이 아닌 종료 코드를 반환합니다. 설정 출력과 테스트에는 모델 가중치가 필요하지 않습니다.

### 백엔드 선택

Python 워커, 프록시와 설정 도구는 macOS, Linux, Windows를 대상으로 합니다. [M4 Pro 실측 결과](docs/m4-pro-24gb-benchmark-notes.md)는 macOS와 Metal 4 환경에 한정됩니다. 런타임의 하드웨어 지원 여부와 [사용 조건](#라이선스)을 먼저 확인하세요. 지원되는 Mac에서는 다음과 같이 설치하고 서버를 관리합니다.

```sh
uv tool install fermion-research
fermion pull neutrino-2
neutrino2-kit serve start
neutrino2-kit serve status
neutrino2-kit serve stop
```

로컬 워커는 요청이 들어오면 `http://127.0.0.1:8000/v1`에 연결할 Fermion을 자동으로 시작합니다. 실행 파일 경로는 `FERMION_BIN`으로 지정합니다. 기본 옵션은 `--ctx 131k --kv auto --effort low --temperature 0 --max-new-ceiling 16384`입니다. 감시 프로세스는 직접 시작한 자식 프로세스만 종료합니다. 유휴 종료를 쓰려면 `NEUTRINO2_IDLE_STOP_SEC`에 양의 초 단위를 지정하세요. 다른 관리자가 시작한 서버는 해당 관리자로 종료하세요.

킷이 시작한 서버는 `pinned_serve.py`를 거쳐 Fermion을 실행합니다. 마지막 사용자 메시지 직전에 프롬프트 스냅샷을 하나 더 저장하므로, 같은 파일에 대한 새 질문이나 같은 디렉터리의 새 `codex exec`는 앞부분을 다시 읽지 않습니다. 적용되면 `/health`에 `"prompt_pins": true`가 표시됩니다. `fermion` 스크립트의 첫 줄이 일반 Python 경로일 때만 적용하며, 아니면 원래 Fermion을 그대로 실행합니다. 파일 내용을 포함한 프롬프트는 기존과 같이 Fermion 캐시(`~/.fermion/studio/prefix_cache`)에 기록될 수 있습니다. 큰 스냅샷은 최근 4개까지 `kit_pins_*`에 남아 재시작 후에도 재사용되며, 토큰당 약 8KB를 차지합니다. 지우려면 이 디렉터리를 삭제하고, 끄려면 서버 환경에 `COLLIDER_NO_PREFIX_CACHE=1`을 지정하세요.

이미 구동 중인 호환 서버를 쓸 때는 워커 환경의 `NEUTRINO2_BASE_URL`에 신뢰할 수 있는 주소를 지정하세요. 상태 경로는 `NEUTRINO2_HEALTH_URL`, 인증 키는 `NEUTRINO2_API_KEY`로 설정합니다. 다른 호스트의 서버는 별도로 기동해야 합니다. 선택한 파일 내용과 diff가 해당 서버에 전송됩니다. 파일 도구에는 `workspace_root`를 지정하고 민감 정보를 미리 확인하세요. 파일명 검사만으로 파일 내용이나 diff 속 비밀값을 걸러낼 수는 없습니다.

## 클라이언트 연결

`neutrino2-kit setup CLIENT`는 기본적으로 `--print`와 같은 설정을 출력합니다. 기존 설정에 병합한 뒤 클라이언트를 다시 시작하세요. 표의 첫 네 대상만 `--write`를 지원합니다. 기존 파일을 변경할 때 같은 폴더에 시각이 붙은 백업을 남기며, 변경 없이 다시 실행하면 백업을 추가하지 않습니다.

| 대상 | 기본 파일 또는 예제 |
| --- | --- |
| [claude](examples/claude.json) | `~/.claude.json` |
| [codex](examples/codex.toml) | `~/.codex/config.toml` |
| [antigravity](examples/antigravity.json) | `~/.gemini/antigravity/mcp_config.json` |
| codex-isolated | 로컬 제공자 설정 `~/.fermion/codex-home/config.toml` |
| [cursor](examples/cursor.json), [windsurf](examples/windsurf.json), [generic](examples/generic.json) | `mcpServers` 항목 복사 |
| [opencode](examples/opencode.json) | `mcp`의 로컬 항목 복사 |

```sh
neutrino2-kit setup codex --print
neutrino2-kit setup codex --write
```

먼저 `neutrino2_health`로 상태를 확인합니다. 필요하면 `auto_wake=true`로 기동합니다. `neutrino2_analyze_files`는 읽기 분량을 제한해 파일을 분석합니다. Python 입력이 크면 기본값 `detail="auto"`가 질문에 나온 정의와 직접 의존 코드만 읽고 그 목록을 Coverage Notice에 표시합니다. 파일 전체가 필요하면 `detail="full"`을 쓰세요. 파일 분석의 기본값은 `reasoning_effort="none"`이며, 기존 `"auto"`도 같은 값으로 처리합니다. 질문 형식에 따라 추론 강도가 바뀌지 않습니다. 계산이나 복잡한 흐름을 추적할 때는 `"low"` 또는 `"medium"`을 지정하고 인용한 근거를 확인하세요. `neutrino2_review_diff`는 작업 트리, 스테이징 영역 또는 커밋 범위를 검토합니다. `neutrino2_draft_patch`는 패치 초안만 작성합니다. **Coverage Notice**에서 빠진 내용을 확인하세요. `neutrino2_ask`의 대화 내역은 현재 워커 프로세스에서만 유지됩니다. [워커 스킬](adapters/skills/neutrino2-worker/SKILL.md)도 참고하세요.

## 선택 어댑터

격리된 Codex에는 Codex CLI, POSIX 셸, curl과 Python 3이 필요합니다. `sh adapters/codex-isolated/codex-neutrino2 --sync`로 동기화한 뒤 같은 런처를 인자 없이 실행하거나 `exec "프로젝트 설명해 줘"`를 붙이세요. `--status`로 서버 지표를 확인합니다. 런처는 로컬 8001 포트에서 8000으로 전달하는 Responses 프록시를 시작합니다. 직접 실행하려면 `neutrino2-proxy`를 쓰고 `http://127.0.0.1:8001/_proxy_health`를 확인하세요. 인증이 없는 프록시는 루프백에서만 사용하세요.

실행할 때마다 `PRIMARY_CODEX_HOME`(기본 `~/.codex`)의 호환 설정으로 격리 설정을 다시 만듭니다. 스킬, 규칙, 에이전트, 지침 파일, 훅은 심볼릭 링크로 공유하므로 편집하면 원본도 바뀝니다. 훅과 가져올 MCP 서버를 먼저 검토하세요. 기본 계정의 인증 정보와 세션은 분리됩니다. 홈 디렉터리는 신뢰하지 않도록 설정하고 에이전트를 비활성화하며 워커 자신의 MCP 등록을 제외합니다. `NEUTRINO2_CODEX_HOME`에는 별도 디렉터리의 절대 경로를, `NEUTRINO2_CODEX_EXCLUDED_MCPS`에는 추가로 제외할 서버 이름을 쉼표로 구분해 지정하세요. 기본값 `NEUTRINO2_CODEX_PROFILE=coding`은 Playwright MCP를 제외합니다. 이 도구 정의만으로 모든 프롬프트에 약 5,900토큰이 추가되기 때문입니다. 브라우저 작업에는 `browser`로 지정하세요.

macOS에서 상시 구동하려면 먼저 필요 시 기동한 서버를 종료하세요. `neutrino2-kit service --print` 또는 `neutrino2-kit service install --dry-run`으로 설정을 검토합니다. 템플릿은 `~/.local/bin/fermion`을 사용합니다. `neutrino2-kit service install --reload`로 등록하고 같은 CLI의 `service status`, `service stop`, `service uninstall`로 관리합니다. 다른 운영체제에서는 해당 시스템의 서비스 관리자를 사용하세요.

### 이전 설치에서 이관

격리 세션을 종료하고 기존 `codex-home/`을 백업하세요. 이 디렉터리가 있는 저장소에서 `sh scripts/apply-local.sh --dry-run`으로 계획을 검토합니다. `sh scripts/apply-local.sh`는 도구를 편집 가능 모드로 재설치하므로 저장소 위치를 유지하세요. 기존 상태를 격리 홈으로 옮기고 충돌하는 파일은 시각이 붙은 백업으로 보존합니다. `~/.local/bin/codex-neutrino2`와 `~/.fermion` 호환 스크립트를 설치하고 Claude, Codex, Antigravity에 스킬을 복사한 뒤 설정을 동기화합니다. macOS에서는 plist를 작성하며 `--reload`를 추가할 때만 서비스를 다시 로드합니다. 복구할 때는 프로세스를 종료하고 저장해 둔 디렉터리와 설정 백업을 복원하세요.

## 개발 및 검증

`uv run --extra dev ruff check src tests scripts`, `uv run --extra dev pytest -v`, `uv run python scripts/verify-install.py`를 실행하세요. 마지막 명령은 임시 환경에서 휠을 빌드하고 설치합니다. [벤치마크 프로파일](bench-profiles/)은 8441 포트의 관리형 서버 또는 8000 포트의 기존 서버를 사용합니다. 테스트에서 하드웨어 벤치마크를 다시 측정하지는 않습니다.

## 라이선스

키트의 자체 코드는 [MIT 라이선스](LICENSE)를 따릅니다. 이 프로젝트는 Fermion Research 및 클라이언트 공급사와 독립적입니다. 모델, 토크나이저, 드래프트 가중치, 네이티브 런타임과 공급사 SDK를 배포하지 않습니다.

[Fermion Research 0.3.46](https://pypi.org/project/fermion-research/0.3.46/)의 Python 코드에는 Apache-2.0이, 별도 모델과 런타임 자료에는 Fermion Community License 1.1이 적용됩니다. 사용 전 해당 버전의 `LICENSE-NEUTRINO-2.md`와 고지를 확인하세요. 상업적 사용에는 [등록](https://fermionresearch.com/phonon/register) 또는 [상용 라이선스](https://fermionresearch.com/deploy)가 필요할 수 있습니다. SDK와 NVIDIA 서빙에는 별도 조건이 있습니다. MIT 라이선스는 공급사 상표 사용권을 부여하지 않습니다. [공개 전 검토 기록](docs/publication-review.md)을 참고하세요.
