"""테스트 계정 생성 (FR-13 준비). 담당: 팀원 1 · 기한 12/1.

Firebase Auth 계정과 Firestore users/{uid} 문서(role)를 함께 만든다.

    uv run python scripts/create_users.py --dry-run     # 무엇을 할지만 출력
    uv run python scripts/create_users.py               # 비밀번호를 입력받아 생성
    uv run python scripts/create_users.py --reset-password   # 이미 있는 4개 계정의 공통 비밀번호만 바꿈

- 비밀번호는 실행할 때 입력받는다. 코드·README·출력에 남기지 않는다.
- 다시 실행해도 안전하다: 이미 있는 계정은 비밀번호와 active를 건드리지 않고 users 문서만 맞춘다.
- --reset-password는 Auth 비밀번호만 바꾼다. uid·users 문서·active는 그대로이고,
  4개 중 하나라도 없으면 아무것도 바꾸지 않고 멈춘다.
- 문서 쓰기가 실패하면 방금 만든 Auth 계정을 지운다 (반쪽 계정 방지).
- 키: .env의 GOOGLE_APPLICATION_CREDENTIALS (저장소 밖 전체 경로).
"""
import argparse
import getpass
import sys
from datetime import datetime, timezone
from typing import NamedTuple

DEFAULT_DOMAIN = "dermapacs.test"  # .test는 실제로 쓰이지 않는 예약 도메인
MIN_PASSWORD = 8


class Account(NamedTuple):
    local: str          # 이메일 @ 앞부분
    role: str
    display_name: str


ACCOUNTS: tuple[Account, ...] = (
    Account("registrar1", "registrar", "등록 담당자 1"),
    Account("reviewer1", "reviewer", "검토자 1"),
    Account("reviewer2", "reviewer", "검토자 2 (미배정 거부 시험용)"),
    Account("admin1", "admin", "관리자 1"),
)


def ensure_user(fb_auth, db, email: str, display_name: str, role: str,
                password: str) -> tuple[str, bool]:
    """계정과 users 문서를 맞춘다. 반환: (uid, 새로 만들었는지)."""
    try:
        uid = fb_auth.get_user_by_email(email).uid
        created = False
    except fb_auth.UserNotFoundError:
        uid = fb_auth.create_user(email=email, password=password,
                                  display_name=display_name).uid
        created = True

    ref = db.collection("users").document(uid)
    doc = {"email": email, "display_name": display_name, "role": role}
    try:
        if created or not ref.get().exists:  # 새 문서일 때만 켜 둔다. 기존 active는 건드리지 않는다
            doc["active"] = True
            doc["created_at"] = datetime.now(timezone.utc)
        ref.set(doc, merge=True)
    except Exception:
        if created:
            fb_auth.delete_user(uid)
        raise
    return uid, created


def reset_passwords(fb_auth, emails: list[str], password: str) -> list[tuple[str, str]]:
    """이미 있는 계정의 비밀번호만 바꾼다. 반환: [(email, uid)].

    users 문서는 읽지도 쓰지도 않는다. 일부 계정만 바뀌지 않도록 먼저 전부 있는지 확인한다.
    """
    found, missing = [], []
    for email in emails:
        try:
            found.append((email, fb_auth.get_user_by_email(email).uid))
        except fb_auth.UserNotFoundError:
            missing.append(email)
    if missing:
        sys.exit("없는 계정이 있어 비밀번호를 바꾸지 않았습니다: " + ", ".join(missing)
                 + " (먼저 --reset-password 없이 실행해 계정을 만드세요)")
    for _, uid in found:
        fb_auth.update_user(uid, password=password)
    return found


def read_password() -> str:
    pw = getpass.getpass(f"테스트 계정 공통 비밀번호 ({MIN_PASSWORD}자 이상): ")
    if len(pw) < MIN_PASSWORD:
        sys.exit(f"비밀번호는 {MIN_PASSWORD}자 이상이어야 합니다.")
    if getpass.getpass("한 번 더: ") != pw:
        sys.exit("두 비밀번호가 다릅니다.")
    return pw


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="테스트 계정 4개 생성")
    parser.add_argument("--domain", default=DEFAULT_DOMAIN, help="이메일 도메인")
    parser.add_argument("--dry-run", action="store_true", help="만들지 않고 계획만 출력")
    parser.add_argument("--reset-password", action="store_true",
                        help="이미 있는 계정의 공통 비밀번호만 바꿈 (uid·users 문서·active 그대로)")
    args = parser.parse_args(argv)

    emails = [(f"{a.local}@{args.domain}", a) for a in ACCOUNTS]
    if args.dry_run:
        for email, a in emails:
            if args.reset_password:
                print(f"[dry-run] 비밀번호 변경 {email:32} {a.role:10}")
            else:
                print(f"[dry-run] {email:32} {a.role:10} {a.display_name}")
        return 0

    from dotenv import load_dotenv
    import firebase_admin
    from firebase_admin import auth as fb_auth, firestore

    load_dotenv()
    password = read_password()
    if not firebase_admin._apps:
        firebase_admin.initialize_app()  # GOOGLE_APPLICATION_CREDENTIALS 사용

    if args.reset_password:
        for email, uid in reset_passwords(fb_auth, [e for e, _ in emails], password):
            print(f"비밀번호 바꿈  {email:32} uid={uid}")
        return 0

    db = firestore.client()

    for email, a in emails:
        uid, created = ensure_user(fb_auth, db, email, a.display_name, a.role, password)
        print(f"{'새로 만듦' if created else '이미 있음'}  {email:32} {a.role:10} uid={uid}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
