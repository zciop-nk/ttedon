# DB 백업·복구 런북 (AWS 서버 한 대 · Postgres)

떼돈 AWS 서버(`deploy/aws/compose.yml`, 서비스 `db` = `pgvector/pgvector:pg17`)의 PostgreSQL을 매일 백업하고,
복구 전에 검증하는 스크립트와 설치 절차다. 비밀번호·AWS 키는 이 저장소에 없다.

| 파일 | 역할 |
|---|---|
| `backup-db.sh` | `db` 컨테이너 안에서 `pg_dump -Fc` → SHA-256 체크섬 → 임시 파일 원자적 이동 → 보관 기간 정리 → (선택) S3 업로드 |
| `verify-backup.sh` | 체크섬 일치 + `pg_restore --list` 읽기 확인. `--scratch-restore` 면 임시 DB에 실제 복구까지 |
| `restore-db.sh` | 체크섬 확인 후 `--confirm-restore` 가 있을 때만 대상 DB를 덮어쓴다 |
| `ttedon-backup.cron` | cron 설치용 파일 (서버 시간대 기준 UTC 18:15 = 한국시간 03:15) |
| `ttedon-backup.timer` · `ttedon-backup.service` | systemd 타이머 (시간대와 무관하게 `Asia/Seoul 03:15`) |
| `backup.env.example` | `/opt/ttedon/backup.env` 설정 템플릿 (비밀값 없음) |
| `tests/test-backup-restore.sh` | 로컬 시험: 문법·mock 실패·보관 정리·S3 훅·실제 PG 복구 왕복 |

## 일정과 보관

- **백업**: 매일 **한국시간 03:15** (`ttedon-backup.timer`, 또는 cron). 서버가 UTC면 cron 줄은 `15 18 * * *` 다.
- **파일 이름**: `/var/backups/ttedon/ttedon-db-<UTC 시각>.dump` + `ttedon-db-<UTC 시각>.dump.sha256` (디렉터리 700, 파일 600)
- **로컬 보관**: `BACKUP_RETENTION_DAYS`(기본 **14일**) 지난 `.dump` 와 짝 체크섬을 함께 삭제한다. 백업 디렉터리의 다른 파일은 건드리지 않는다.
- **오프사이트**: `BACKUP_S3_URI` 가 비어 있으면 **건너뛴다**(실패 아님). 값이 있으면 dump와 체크섬을 같은 이름으로 올린다.

## RPO · RTO

| 항목 | 값 | 비고 |
|---|---|---|
| RPO (잃어도 되는 최대 데이터) | **24시간** | 매일 1회 백업. 03:15 이후 데이터는 다음 백업 전 장애 시 잃는다 |
| RTO (복구 목표 시간) | **15분 이내 (목표)** | 검증 → 백엔드 중지 → 복구 → 재기동. 2GB 서버·DB 수십 MB 기준 추정치며 복구 훈련 때 실측해 갱신한다 |
| 보관 | 로컬 14일 | `BACKUP_RETENTION_DAYS` |
| 한 실패 | cron/타이머 실패는 로그(`/var/log/ttedon-backup.log` 또는 `journalctl -u ttedon-backup`)에 남는다 | 아래 "확인" 절차를 주 1회 돌린다 |

> **한계**: 로컬 백업은 서버와 같은 디스크에 있다. 인스턴스·EBS를 잃으면 백업도 사라진다.
> 서버 밖 보관이 필요하면 [S3 업로드](#s3-업로드-오프사이트-보관)를 켠다.

## 동작 방식

```
backup-db.sh
  1. BACKUP_DIR 생성(700), flock으로 동시 실행 방지
  2. ttedon exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc -Z 6 --no-owner --no-privileges'
     → 컨테이너 안 로컬 소켓(trust)으로 실행. 비밀번호가 호스트·스크립트·로그에 남지 않는다
  3. 같은 디렉터리 임시 파일에 기록 → SHA-256 계산 → mv 로 원자적 이동 (실패하면 임시 파일 삭제, 반쪽 백업 없음)
  4. 보관 기간 지난 ttedon-db-*.dump 와 .sha256 삭제 (+ 오래된 .partial, 짝 없는 .sha256)
  5. BACKUP_S3_URI 가 있으면 aws s3 cp 로 dump → 체크섬 순서로 업로드 (실패 시 종료 코드 1, 로컬 백업은 남음)
```

`ttedon` 래퍼(`/usr/local/bin/ttedon`)가 있으면 그걸 쓰고, 없으면 `docker compose -f deploy/aws/compose.yml`(+ `/opt/ttedon/compose.env`)로 같은 일을 한다.
로컬 개발·시험은 `TTEDON_DB_MODE=local` 로 PATH의 `pg_dump`·`pg_restore`·`psql` 과 libpq 환경변수(`PGHOST`·`PGPORT`·`PGUSER`·`PGDATABASE`…)를 쓴다.

## 서버 설치

서버 저장소는 `/opt/ttedon-src`(README의 EC2 사용자 데이터와 같다). 다른 경로면 아래 파일의 경로를 바꾼다.

```bash
# 1) 설정 파일 (비밀값 없음)
sudo install -m 600 deploy/aws/backup.env.example /opt/ttedon/backup.env
sudoedit /opt/ttedon/backup.env          # BACKUP_DIR, BACKUP_RETENTION_DAYS, (선택) BACKUP_S3_URI

# 2) 스케줄러: systemd 타이머(권장, 시간대 무관) 또는 cron 중 하나만
sudo cp deploy/aws/ttedon-backup.service deploy/aws/ttedon-backup.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now ttedon-backup.timer
systemctl list-timers ttedon-backup.timer    # NEXT 확인

# 또는 cron (Ubuntu/Debian cron은 서버 시간대 기준. UTC 서버면 18:15 UTC = 03:15 KST)
sudo install -m 644 deploy/aws/ttedon-backup.cron /etc/cron.d/ttedon-backup
```

수동 실행·확인:

```bash
sudo deploy/aws/backup-db.sh --dry-run                 # 명령·파일 이름·S3 대상만 출력 (아무것도 만들지 않음)
sudo deploy/aws/backup-db.sh                           # 지금 한 번 백업
ls -l /var/backups/ttedon/
sudo deploy/aws/verify-backup.sh /var/backups/ttedon/ttedon-db-<시각>.dump
```

> 서버에 `pg_dump`/`pg_restore`/`psql` 클라이언트를 따로 설치할 필요가 없다. docker 모드는 전부 `db` 컨테이너 안에서 돈다.
> cron·타이머 경로는 저장소 체크아웃(`/opt/ttedon-src`)의 스크립트를 직접 실행한다. 새 커밋을 받을 때(`git checkout`) 이 파일들도 함께 갱신된다.

## 확인 (주 1회, 1분)

```bash
# 최신 백업 찾기
LATEST=$(ls -1t /var/backups/ttedon/ttedon-db-*.dump | head -1)

# 체크섬 + pg_restore --list (DB는 건드리지 않음)
sudo deploy/aws/verify-backup.sh "$LATEST"

# 실제 복구 가능한지: 임시 DB(ttedon_verify_…)에 복구 → 테이블 수 비교 → 임시 DB 삭제
sudo deploy/aws/verify-backup.sh --scratch-restore "$LATEST"
```

- 종료 코드 0 = 통과. 체크섬 불일치·손상·목록 실패면 0이 아니게 끝나고 이유를 stderr에 찍는다.
- 로그가 없는 날(타이머 미실행), `ERROR` 가 있는 날은 다음 백업 전에 원인을 본다.

## 복구 절차 (실제 장애)

> `restore-db.sh` 는 대상 DB를 **덮어쓴다**. `--confirm-restore` 없이 부르면 아무것도 바꾸지 않고 종료 코드 2로 끝난다.
> 체크섬이 다르면 복구하지 않는다. 복구는 `pg_restore --clean --if-exists --single-transaction` 으로 한 트랜잭션에서 실행하므로
> 중간에 실패하면 대상 DB는 복구 전 그대로다.

```bash
# 1. 백업 먼저 검증 (어느 파일로 되돌릴지 정한다)
ls -1t /var/backups/ttedon/ttedon-db-*.dump | head
sudo deploy/aws/verify-backup.sh /var/backups/ttedon/ttedon-db-<시각>.dump

# 2. 백엔드를 멈춰 쓰기·잠금 경합을 막는다 (db는 그대로 둔다)
sudo ttedon stop backend

# 3. 복구 (대상 DB 기본값 = db 컨테이너의 POSTGRES_DB, 지금은 kch)
sudo deploy/aws/restore-db.sh --confirm-restore \
  /var/backups/ttedon/ttedon-db-<시각>.dump
#    연결이 남아 잠금이 걸리면:  --terminate-connections 추가

# 4. 백엔드 기동·확인
sudo ttedon start backend
curl -sS https://<서버 주소>/health/ready
```

- 복구 후 `복구 완료: 대상 DB=kch, 테이블 N개` 가 찍힌다. 앱은 기동 시 `CREATE TABLE IF NOT EXISTS` 를 돌리므로 표가 모자라도 앱이 켜지며 채운다.
- **알아둘 점**: `--clean` 은 백업에 있는 객체를 지우고 다시 만든다. **백업에 없던 객체(백업 이후 새로 생긴 표 등)와 그 행은 남는다.**
  완전히 비운 뒤 복구가 필요하면 `kch` 대신 새 DB를 만들어 복구한 뒤 `DATABASE_URL`·`POSTGRES_DB` 를 바꾸는 방법을 쓴다(별도 작업).
- 복구 전 상태를 남기고 싶으면 2단계 전에 `sudo deploy/aws/backup-db.sh` 를 한 번 돌려 현재 시점 백업을 만들어 둔다.

## 복구 훈련 (월 1회)

운영 DB를 건드리지 않고 같은 절차를 연습한다.

```bash
LATEST=$(ls -1t /var/backups/ttedon/ttedon-db-*.dump | head -1)
sudo deploy/aws/verify-backup.sh --scratch-restore "$LATEST"   # 임시 DB 복구→확인→삭제까지 자동
```

기록할 것: 백업 시각, 파일 크기, `verify-backup.sh --scratch-restore` 통과 여부, 걸린 시간, 테이블 수. 실측한 복구 시간으로 위 RTO 표를 갱신한다.

## S3 업로드 (오프사이트 보관)

로컬 백업과 같은 파일(`.dump`, `.dump.sha256`)을 다른 저장소에 한 벌 더 둔다. 스크립트에는 자격증명이 없고, **EC2 인스턴스 역할**로 AWS CLI가 인증한다.

1. **버킷**: 예 `s3://ttedon-db-backups-<계정ID>/postgres/` (서울 리전 `ap-northeast-2`, AWS 콘솔 또는 `aws s3 mb`).
   - 퍼블릭 액세스 차단 켜기, **버전 관리 켜기**, 기본 암호화(SSE-S3 또는 SSE-KMS) 켜기, TLS만 허용하는 버킷 정책.
   - 수명 주기 규칙 예: 30일 뒤 Standard-IA, 365일 뒤 만료(보관 정책은 결정해서 정한다).
2. **IAM 역할**: EC2에 인스턴스 프로파일로 붙인다. 정책은 이 접두사만:

   ```json
   {
     "Version": "2012-10-17",
     "Statement": [
       { "Effect": "Allow", "Action": "s3:PutObject", "Resource": "arn:aws:s3:::ttedon-db-backups-<계정ID>/postgres/*" },
       { "Effect": "Allow", "Action": "s3:GetObject", "Resource": "arn:aws:s3:::ttedon-db-backups-<계정ID>/postgres/*" },
       { "Effect": "Allow", "Action": "s3:ListBucket", "Resource": "arn:aws:s3:::ttedon-db-backups-<계정ID>", "Condition": { "StringLike": { "s3:prefix": ["postgres/*"] } } }
     ]
   }
   ```

   액세스 키를 서버 파일·저장소에 넣지 않는다.
3. **AWS CLI**: `sudo apt-get install -y awscli` → `aws sts get-caller-identity` 로 역할 확인.
4. **켜기**: `/opt/ttedon/backup.env` 에 `BACKUP_S3_URI=s3://ttedon-db-backups-<계정ID>/postgres/` (끝 `/` 없어도 스크립트가 붙인다).
5. **시험**: `sudo deploy/aws/backup-db.sh` → 로그에 `S3 업로드 완료` → `aws s3 ls s3://ttedon-db-backups-<계정ID>/postgres/` 에 `.dump` 와 `.dump.sha256` 두 파일.
6. **S3에서 복구**: 두 파일을 내려받아 `verify-backup.sh` 로 확인한 뒤 `restore-db.sh --confirm-restore` 로 복구한다.

   ```bash
   aws s3 cp s3://ttedon-db-backups-<계정ID>/postgres/ttedon-db-<시각>.dump /tmp/
   aws s3 cp s3://ttedon-db-backups-<계정ID>/postgres/ttedon-db-<시각>.dump.sha256 /tmp/
   sudo deploy/aws/verify-backup.sh /tmp/ttedon-db-<시각>.dump
   ```
7. **비용(추정)**: DB 덤프가 50MB/일이면 14일 ≈ 700MB + 버전 보관. S3 Standard 약 $0.023/GB·월 기준 월 $0.02 안팎. 실제 크기는 `ls -lh /var/backups/ttedon/` 로 확인한다.

업로드가 실패하면 `backup-db.sh` 는 종료 코드 1로 끝나고 로컬 백업은 그대로 남는다(`S3 업로드 실패` 로그).

## 환경변수

| 변수 | 기본값 | 설명 |
|---|---|---|
| `BACKUP_DIR` | `/var/backups/ttedon` | 백업 저장 디렉터리 (700) |
| `BACKUP_RETENTION_DAYS` | `14` | 로컬 보관 일수 (1 이상 정수) |
| `BACKUP_S3_URI` | 없음 | `s3://버킷/경로/`. 비어 있으면 S3 업로드를 건너뛴다 |
| `TTEDON_DB_MODE` | `docker` | `docker`(서버: `ttedon` 또는 `docker compose`) 또는 `local`(PATH의 PG 클라이언트 + libpq `PG*` env) |
| `DB_SERVICE` | `db` | compose 의 DB 서비스 이름 |
| `DB_NAME` | 없음 | `local` 모드에서만 `pg_dump --dbname` 으로 넘김 (비우면 `PGDATABASE`) |
| `RESTORE_TARGET_DB` | 컨테이너 `POSTGRES_DB` / `PGDATABASE` | `restore-db.sh --target-db` 의 기본값 |
| `PGMAINTENANCE_DB` | `postgres` | `verify-backup.sh --scratch-restore` 가 임시 DB를 만들 때 쓰는 유지보수 DB |

## 시험 (로컬)

```bash
bash deploy/aws/tests/test-backup-restore.sh
```

- 문법(`bash -n`), `shellcheck`(있으면), mock `pg_dump`·`aws`·`ttedon` 으로 실패 시 원자성·보관 정리·S3 훅·체크섬 오류·`--confirm-restore` 거부를 확인한다.
- 로컬 PostgreSQL 서버 바이너리(`initdb`·`pg_ctl`·`pg_dump`·`pg_restore`·`psql`)가 있으면(`PATH` 또는 `PG_BIN_DIR`) PG 16 임시 클러스터를 띄워 실제 `pg_dump` → 체크섬 → `pg_restore --list` → 임시 DB 복구 → 덮어쓰기 복구 왕복까지 확인한다. 없으면 이 절만 건너뛴다.
