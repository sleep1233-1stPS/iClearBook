"""SMTP 메일 발송 (다음·네이버·지메일 등)."""
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr

KNOWN_SMTP = {
    "daum.net": ("smtp.daum.net", 465), "hanmail.net": ("smtp.daum.net", 465),
    "naver.com": ("smtp.naver.com", 465), "gmail.com": ("smtp.gmail.com", 465),
}


class MailError(Exception):
    pass


def fill(template, values):
    out = template or ""
    for k, v in values.items():
        out = out.replace("{" + k + "}", str(v))
    return out


def smtp_for(settings):
    host = (settings.get("mail_smtp_host") or "").strip()
    port = (settings.get("mail_smtp_port") or "").strip()
    domain = (settings.get("mail_address") or "").split("@")[-1].lower()
    if not host and domain in KNOWN_SMTP:
        host, default_port = KNOWN_SMTP[domain]
        port = port or str(default_port)
    if not host:
        raise MailError("설정에서 SMTP 서버를 입력해 주세요.")
    return host, int(port or 465)


def _login(server, settings, sender, password):
    """로그인 아이디를 따로 적었으면 그것만, 아니면 전체 메일 주소 → @ 앞 아이디 순서로 시도한다."""
    explicit = (settings.get("mail_login_id") or "").strip()
    candidates = [explicit] if explicit else [sender, sender.split("@")[0]]
    last = None
    for user in candidates:
        try:
            server.login(user, password)
            return
        except smtplib.SMTPAuthenticationError as exc:
            last = exc
    raise last


def send(settings, to_addr, subject, body, attachments=(), smtp_factory=None):
    sender = (settings.get("mail_address") or "").strip()
    password = settings.get("mail_password") or ""
    if not sender or not password:
        raise MailError("설정에서 보내는 메일 주소와 비밀번호를 입력해 주세요.")
    if not to_addr or "@" not in to_addr:
        raise MailError("받는 메일 주소가 올바르지 않습니다.")
    msg = EmailMessage()
    msg["From"] = formataddr((settings.get("mail_sender_name") or "", sender))
    msg["To"] = to_addr
    msg["Subject"] = subject
    msg.set_content(body)
    for filename, data, mime in attachments:
        maintype, subtype = mime.split("/")
        msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=filename)
    host, port = smtp_for(settings)
    try:
        if smtp_factory:
            server = smtp_factory(host, port)
        elif port == 465:
            server = smtplib.SMTP_SSL(host, port, context=ssl.create_default_context(), timeout=30)
        else:
            server = smtplib.SMTP(host, port, timeout=30)
            server.starttls(context=ssl.create_default_context())
        with server:
            _login(server, settings, sender, password)
            server.send_message(msg)
    except smtplib.SMTPAuthenticationError as exc:
        detail = exc.smtp_error.decode("utf-8", "replace") if isinstance(exc.smtp_error, bytes) else str(exc.smtp_error)
        raise MailError(
            "로그인에 실패했습니다. 확인할 것: "
            "① 다음 메일 환경설정 → IMAP/POP3 → 'IMAP/SMTP 사용'을 '사용함'으로 저장했는지 "
            "② 카카오계정으로 로그인하는 다음 메일이면 로그인 비밀번호가 아니라 '앱 비밀번호'를 넣었는지 "
            "(카카오계정 2단계 인증을 켠 뒤 다음 회원정보 → 계정 보안에서 발급) "
            f"③ '로그인 아이디'를 비웠다면 메일 주소와 @ 앞 아이디 둘 다 시도했습니다. [서버 응답: {exc.smtp_code} {detail}]"
        ) from exc
    except (smtplib.SMTPException, OSError) as exc:
        raise MailError(f"메일을 보내지 못했습니다: {exc}") from exc
