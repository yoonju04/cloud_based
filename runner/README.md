# CARLA 실행기 (runner)

코드 인계(1단계)나 새 버전이 올라오면 서버가 CARLA 작업을 큐에 넣고, 이 실행기가 가져가서 **실제 CARLA 0.9.16**으로 돌린 뒤
결과 JSON + MP4를 올려요. 실행기가 서버를 polling 하므로 PC에 들어오는 포트는 필요 없어요.

지금: 사내 PC (RTX 5070, Windows). 나중에: AWS GPU 서버 (Linux) — 같은 carla_runner.py를 설정만 바꿔서 그대로 써요.

## Windows (데모 날)

1. CARLA는 화면 없이(-RenderOffScreen) 실행기가 알아서 켜요. 이미 2000번 포트에 떠 있으면 그대로 써요.
2. 처음 한 번: 토큰 파일 만들기 (토큰은 화면에 안 나와요, runner.env.local은 git에 안 올라가요)

       powershell -File runner\new_token.ps1 -Api http://127.0.0.1:8089 -Python C:\Users\omen\dev\v2b_rec\.venv-rec\Scripts\python.exe

   서버(API)도 같은 HANDOFF_RUNNER_TOKEN 값을 환경변수로 가져야 해요. AWS에서는 terraform var runner_token
   (TF_VAR_runner_token) → Secrets Manager → API 태스크 환경변수로 들어가요.
3. 켜기 / 끄기 (창 없이 백그라운드)

       powershell -File runner\start_runner.ps1
       powershell -File runner\stop_runner.ps1

   로그: runner\logs\runner.log. 화면의 "클라우드 SIL (CARLA) 실행기"가 "연결됨"이 되면 준비 끝.

## Linux (AWS GPU 서버)

runner/runner.env.local에 HANDOFF_API, HANDOFF_RUNNER_TOKEN, RUNNER_PYTHON, CARLA_EXE(/opt/carla/CarlaUE4.sh), RUNNER_NAME을 넣고
"runner/start_runner.sh". 끄기: kill "$(cat runner/runner.pid)".

## 설정 (환경변수 또는 runner.env.local)

| 키 | 기본값 | 뜻 |
|---|---|---|
| HANDOFF_API | http://127.0.0.1:8089 | 서버 주소 |
| HANDOFF_RUNNER_TOKEN | (필수) | 서버와 같은 공유 토큰 |
| RUNNER_CARLA_HOST / RUNNER_CARLA_PORT / RUNNER_CARLA_TOWN | 127.0.0.1 / 2000 / Town04_Opt | 실행할 CARLA (사용자 CARLA_PORT 환경변수는 무시하고 프로세스마다 이 값으로 넣어요) |
| CARLA_EXE / CARLA_ARGS | - / -RenderOffScreen -quality-level=Low | CARLA가 꺼져 있을 때 켜는 방법 |
| RUNNER_PYTHON | 현재 python | carla + imageio-ffmpeg가 깔린 python |
| RUNNER_POLL_S / RUNNER_JOB_TIMEOUT_S | 2 / 900 | polling 간격, 작업 제한 시간 |

CARLA 연결이 실패하면 한 번 다시 시도하고, 그래도 안 되면 한국어 사유로 작업을 "실패"로 보고해요. 결과는 서버가 코드 해시·시뮬레이터·시나리오를 확인한 뒤에만 받아요.

## 개발자 PC esmini 실행기 (esmini_runner.py)

케이스 화면의 **"내 PC esmini로 돌리기"**를 누르면 서버가 esmini 작업을 큐에 넣고, 개발자 PC의 이 실행기가 가져가서
같은 버전의 코드를 esmini로 **로컬 조건(이상적)과 SIL 조건** 두 번 돌린 뒤 결과를 올려요. zip을 받거나 터미널을 열 필요가 없어요.
CARLA 실행기와 같은 토큰(HANDOFF_RUNNER_TOKEN)을 쓰지만 큐는 따로라서 서로의 작업을 가져가지 않아요.

1. 처음 한 번: `powershell -ExecutionPolicy Bypass -File runner\setup_esmini_runner.ps1`
   케이스 페이지 주소와 토큰(서버의 HANDOFF_RUNNER_TOKEN)을 물어보고, 서버에 붙는지 확인한 뒤 runner\esmini.env.local(git에 안 올라가요)에
   저장해요. 바로 켜지고, 다음부터는 Windows에 로그인할 때 자동으로 켜져요. 꺼져 있으면 케이스 화면의 실행 버튼이 켜요(`handoff-esmini://` 링크, 브라우저가 열지 물어봐요). 해제는 같은 명령에 `-Remove`.
   이 실행기는 서버가 보낸 코드를 이 PC에서 돌려요. 믿는 서버에만 붙이고, 그 서버는 접속 IP를 제한해 두세요.
2. 직접 켜기 / 끄기: `powershell -File runner\start_esmini_runner.ps1` / `powershell -File runner\stop_esmini_runner.ps1`
   (pipeline\.venv의 python을 써요). 로그: runner\logs\esmini_runner.log. 케이스 화면에 "연결됨"이 뜨면 준비 끝.
