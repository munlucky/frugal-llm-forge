# codex-neutrino2

Apple Silicon (M4 Pro 24 GB) 환경에서 **Neutrino-2 (26.4B, 131K Fermion-KV Compact)**를 상시 로컬 서빙하고, 기존 유료 구독(Codex / Claude Code / Antigravity)과 공존하는 **공유 MCP 워커** 및 **격리된 Neutrino-2 전용 Codex CLI**를 관리하는 스크립트·설정 저장소입니다.

> **Powered by Neutrino, Fermion Research.**

## 저장소 구조

| 경로 | 역할 | 배포/연동 위치 |
| --- | --- | --- |
| `codex-neutrino2` | 격리 Codex CLI 런처 (`-c model="neutrino-2"` 강제, 프록시/자동 기동) | `~/.local/bin/codex-neutrino2` (symlink) |
| `neutrino2-responses-proxy.py` | Codex CLI v0.180+ `type: "namespace"` 툴을 `fermion`용 flat `function`으로 변환 (`127.0.0.1:8001 -> 8000`) | 런처가 자동 기동 |
| `sync-from-codex.py` | `~/.codex`의 스킬·규칙·에이전트·호환 MCP·신뢰 프로젝트를 `codex-home/`에 자동 동기화 (`$HOME`은 `untrusted` 고정) | 런처 실행 시 자동 실행 |
| `codex-models.json` | Codex CLI용 `neutrino-2` 131K 모델 카탈로그 | `codex-home/config.toml`에서 참조 |
| `worker/neutrino2_worker_mcp.py` | Codex·Claude·AGY 공용 Read-Only MCP 워커 (`neutrino2_health`, `analyze_files`, `review_diff`, `draft_patch`, `ask`) | `~/.fermion/neutrino2_worker_mcp.py` (symlink) |
| `worker/neutrino2_lifecycle.py` | 서버 헬스 체크 및 미기동 시 자동 기동 헬퍼 (`IDLE_STOP_SEC=0` 상시 유지 기본) | `~/.fermion/neutrino2_lifecycle.py` (symlink) |
| `launchd/com.fermion.neutrino2.plist` | macOS 상시 서빙 LaunchAgent 템플릿 (`__HOME__` 치환, `--ctx 131k --kv auto --effort low --temperature 0`) | `~/Library/LaunchAgents/com.fermion.neutrino2.plist` |
| `skills/neutrino2-worker/SKILL.md` | 에이전트용 `neutrino2-worker` 호출 가이드 스킬 | `~/.gemini/config/skills/`, `~/.claude/skills/`, `~/.codex/skills/` |
| `bench-profiles/` | 로컬 모델 벤치마크 프로파일 JSON | 참고/벤치마크용 |
| `docs/m4-pro-24gb-benchmark-notes.md` | M4 Pro 24 GB 실측 벤치마크 및 서빙 최적화 기록 | 문서 |
| `scripts/apply.sh` | 심볼릭 링크·스킬·LaunchAgent 반영 스크립트 (`--reload` 지원) | 수동 실행 |

> `codex-home/`는 SQLite DB, 세션 로그, 자동 생성 `config.toml`, `~/.codex` 심볼릭 링크 등 런타임 상태 디렉토리이므로 `.gitignore`로 제외됩니다.

## 사전 요구 사항

이 저장소는 모델 가중치나 외부 런타임 바이너리를 포함하지 않습니다. 사용 전 아래 도구를 별도 설치해야 합니다.

- `fermion-research` (`uv tool install fermion-research`, `fermion pull neutrino-2`)
- OpenAI Codex CLI (`codex`) — 격리 `codex-neutrino2` 런처 사용 시
- Python 3.11+ 및 `uv`

## 설치 및 반영

```bash
# 심볼릭 링크·스킬·LaunchAgent plist 반영 (기존 서비스 재시작 없음)
./scripts/apply.sh

# LaunchAgent 등록 및 서비스 (재)기동까지 함께 적용
./scripts/apply.sh --reload
```

## 사용법

```bash
# Neutrino-2 서버 상태 확인
codex-neutrino2 --status

# ~/.codex 설정/스킬 수동 강제 동기화
codex-neutrino2 --sync

# 현재 프로젝트에서 Neutrino-2 전용 Codex TUI 시작
cd /path/to/your-project
codex-neutrino2

# 단발성 비대화형 실행
codex-neutrino2 exec "설치된 스킬 목록을 요약해줘"
```

## 라이선스 및 고지 사항

- 이 저장소의 스크립트·설정·문서는 [MIT License](./LICENSE)로 제공됩니다.
- **서드파티 구성 요소 미포함**: Neutrino-2 모델 가중치·드래프트 트리·토크나이저·컴파일된 Metal 런타임(`fermion-research`) 및 OpenAI Codex CLI는 이 저장소에 포함되지 않으며, 각 제공자의 라이선스가 적용됩니다.
  - **Neutrino-2** (Fermion Research): `fermion-research` Python 래퍼는 Apache-2.0, Neutrino-2 모델 가중치 및 번들 Metal 4 런타임은 **Fermion Community License 1.1** (개인·비상업·연구·교육 및 연매출/누적투자 각 USD 1M 미만 등록 조직 무료, 그 외 상업 라이선스 필요)을 따릅니다.
- **상표 및 비제휴 고지**: "Neutrino", "Phonon", "Fermion Research"는 Fermion Research, Inc.의 상표입니다. OpenAI/Codex, Anthropic/Claude, Google/Antigravity 등 언급된 제품명은 각 소유자의 상표이며, 이 저장소는 해당 기업들과 공식 제휴 관계가 없는 개인 설정·도구 모음입니다.
