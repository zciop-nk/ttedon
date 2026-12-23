# 자동 확인을 켜면 서버가 시작하지 못하던 문제 (2026-12-23)

- 브랜치 `fix/scheduler-startup`, 시작 `97baaf2`. S 시나리오와 승인·발송 규칙은 바꾸지 않았다.

## 무슨 일이 있었나

- 배포 서버(`97baaf2`)에서 `SCHEDULER_ENABLED=true`로 바꾸자 백엔드가 `AttributeError: 'FastAPI' object has no attribute 'add_event_handler'`로 시작하지 못했다. 몇 분 동안 API가 502를 냈다.
- `SCHEDULER_ENABLED=false`로 되돌려 복구했다. 지금도 꺼져 있다.
- 설치된 FastAPI 0.168에는 `add_event_handler`가 없다. 스케줄러를 켠 상태의 시작을 확인하는 테스트가 없어 미리 잡지 못했다.

## 바꾼 것

- `app/scheduler/runner.py`: 앱의 기존 lifespan을 감싸서 스케줄러를 함께 켜고 끈다.
- `tests/test_scheduler_startup.py`: 켠 상태로 앱을 시작하고 끝내기, 기존 시작 작업 유지, 끈 상태에서는 작업을 만들지 않는지 확인한다.

## 확인

- 백엔드(음성 테스트 파일 제외) 3묶음 병렬: 3074 통과, 197 건너뜀, 실패 0. ruff 통과.
- 로컬에서 `SCHEDULER_ENABLED=true`로 실제 서버를 켜 `/health` 200을 확인했다. 메모리 저장소, stub 로그인, 유료 호출 0건.

## 확인하지 못한 것

- Postgres를 쓰는 배포 서버에서 자동 확인이 도는 것. 배포한 뒤 켜고 확인해야 한다.
