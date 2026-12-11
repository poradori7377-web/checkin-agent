import imaplib
import logging
import os
import re
import smtplib
import ssl
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import parseaddr

from booking import view
from reservation_mail import queue_reservation


log = logging.getLogger(__name__)
SMTP_HOST = os.getenv('CHECKIN_SMTP_HOST', '')
MAIL_FROM = os.getenv('CHECKIN_MAIL_FROM', '')
IMAP_HOST = os.getenv('CHECKIN_IMAP_HOST', '')
IMAP_USER = os.getenv('CHECKIN_IMAP_USER', '')
IMAP_PASSWORD = os.getenv('CHECKIN_IMAP_PASSWORD', '')
IMPORT_MAILBOX = os.getenv('CHECKIN_IMPORT_MAILBOX', '')
LOCAL_MAIL_TEST = os.getenv('CHECKIN_LOCAL_MAIL_TEST') == '1'
MAIL_READY = bool(SMTP_HOST and MAIL_FROM)
IMAP_READY = bool(IMAP_HOST and IMAP_USER and IMAP_PASSWORD)

if LOCAL_MAIL_TEST and (SMTP_HOST != '127.0.0.1' or IMAP_HOST != '127.0.0.1'):
    raise ValueError('테스트 메일은 로컬 메일 서버에서만 사용할 수 있어요.')


def test_email(address):
    return parseaddr(address)[1].lower().endswith('@checkin.test')


def confirmation_message_id(host_token):
    domain = parseaddr(MAIL_FROM)[1].split('@')[-1]
    return f'<checkin.{host_token}@{domain}>'

STATUS_LABELS = {'confirmed': '숙소 예약 확인 완료', 'missing': '숙소에서 예약을 찾지 못함',
                 'unavailable': '입실 어려움', 'replied': '답변 도착 · 예약 확인 미완료'}
REPLY_CODES = {
    'CONFIRMED': 'confirmed', 'NOT FOUND': 'missing', 'UNAVAILABLE': 'unavailable',
    'CHECK-IN IS CONFIRMED': 'confirmed', 'WE CANNOT FIND YOUR RESERVATION': 'missing',
    '예약 확인 완료': 'confirmed', '입실 가능': 'confirmed', '입실 가능합니다': 'confirmed', '예약을 찾을 수 없음': 'missing',
    '예약을 찾을 수 없습니다': 'missing', '입실 불가': 'unavailable',
    '予約確認完了': 'confirmed', 'チェックイン可能': 'confirmed', 'チェックイン可能です': 'confirmed',
    '予約が見つかりません': 'missing', 'チェックイン不可': 'unavailable',
}
SUBJECT = {'ko': '숙소 예약 확인 요청', 'en': 'Please confirm the reservation', 'ja': '宿泊予約の確認のお願い'}
PROMPT = {
    'ko': '예약번호·투숙객명·입실 날짜를 예약 시스템에서 대조한 뒤 링크에서 결과를 선택해 주세요. 이메일로 답할 때 첫 줄에는 아래 문구 중 하나만 적고, 다음 줄에 확인한 예약번호와 날짜를 알려주세요: 예약 확인 완료 / 예약을 찾을 수 없음 / 입실 불가. 일반 회신은 다른 문장으로 시작해 주세요.',
    'en': 'Please match the guest name, booking reference, and check-in date in your reservation system, then reply through the link. For email, put exactly one of these on the first line, followed by the reference and date you checked: CONFIRMED / NOT FOUND / UNAVAILABLE. Start with another sentence for a general reply.',
    'ja': '予約システムで宿泊者名・予約番号・チェックイン日を照合してから、リンクで結果を選択してください。メールで回答する場合、1行目には次のいずれかのみを記入し、2行目に照合した予約番号と日付を記入してください：「予約確認完了」「予約が見つかりません」「チェックイン不可」。通常の返信は別の文章から始めてください。',
}


def send(message):
    port = int(os.getenv('CHECKIN_SMTP_PORT', '465'))
    if LOCAL_MAIL_TEST:
        if not test_email(str(message['From'])) or not test_email(str(message['To'])):
            raise ValueError('테스트 메일은 checkin.test 주소로만 보낼 수 있어요.')
        with smtplib.SMTP(SMTP_HOST, port, timeout=12) as connection:
            connection.send_message(message)
        return
    context = ssl.create_default_context()
    if port == 465:
        connection = smtplib.SMTP_SSL(SMTP_HOST, port, context=context, timeout=12)
    else:
        connection = smtplib.SMTP(SMTP_HOST, port, timeout=12)
    with connection:
        if port != 465:
            connection.starttls(context=context)
        username = os.getenv('CHECKIN_SMTP_USER')
        if username:
            connection.login(username, os.environ['CHECKIN_SMTP_PASSWORD'])
        connection.send_message(message)


def send_next(store, origin, kind):
    row = store.claim_mail(kind)
    if not row:
        return
    data = view(row, 'traveler', origin)
    booking = data['booking']
    message = EmailMessage()
    message['From'] = MAIL_FROM
    success = False
    try:
        if kind == 'delivery':
            language = booking['language']
            message['To'] = row['property_email']
            message['Subject'] = SUBJECT[language]
            message['Message-ID'] = confirmation_message_id(row['host'])
            if IMAP_READY:
                message['Reply-To'] = os.getenv('CHECKIN_REPLY_TO', MAIL_FROM)
            prompt = f'\n\n{PROMPT[language]}' if IMAP_READY else ''
            message.set_content(data['request_message'] + prompt)
        else:
            message['To'] = row['traveler_email']
            label = STATUS_LABELS[data['status']]
            message['Subject'] = f'숙소 예약 확인 결과 · {label}'
            message.set_content(f"{booking['property_name']}의 답변이 도착했어요.\n{label}\n\n{data['traveler_url']}")
        send(message)
        success = True
    except (OSError, smtplib.SMTPException, ValueError, KeyError) as error:
        log.warning('Could not verify %s delivery (%s)', kind, type(error).__name__)
    finally:
        store.complete_mail(row['traveler'], kind, success)


def parse_reply(message):
    reply = str(message.get('In-Reply-To', ''))
    match = re.search(r'<checkin\.([A-Za-z0-9_-]{32})@[^>\s]+>', reply)
    sender = parseaddr(str(message.get('From', '')))[1]
    if not match or not sender:
        return None
    part = message.get_body(preferencelist=('plain',))
    content = part.get_content() if part else ''
    lines = []
    for line in content.splitlines():
        if line.lstrip().startswith('>') or re.match(r'^(?:On .+ wrote:|-----Original Message-----)', line, re.I):
            break
        if line.strip():
            lines.append(line.strip())
    first_line = lines[0].upper().strip(' .。!！') if lines else ''
    return match[1], sender, REPLY_CODES.get(first_line, 'pending'), '\n'.join(lines)[:500] or '숙소가 이메일로 회신했어요. 메일의 본문 형식을 확인해 주세요.'


def collect_replies(store):
    mailbox = imaplib.IMAP4 if LOCAL_MAIL_TEST else imaplib.IMAP4_SSL
    with mailbox(IMAP_HOST, int(os.getenv('CHECKIN_IMAP_PORT', '993')), timeout=12) as inbox:
        inbox.login(IMAP_USER, IMAP_PASSWORD)
        inbox.select(os.getenv('CHECKIN_IMAP_MAILBOX', 'INBOX'))
        status, results = inbox.uid('search', None, 'UNSEEN', 'HEADER', 'In-Reply-To', '"<checkin."')
        if status != 'OK':
            return
        for uid in results[0].split()[:50]:
            status, body = inbox.uid('fetch', uid, '(BODY.PEEK[]<0.131072>)')
            if status != 'OK':
                continue
            raw = next((entry[1] for entry in body if isinstance(entry, tuple)), None)
            if raw:
                try:
                    reply = parse_reply(BytesParser(policy=policy.default).parsebytes(raw))
                except (LookupError, UnicodeError, ValueError):
                    continue
                if reply:
                    store.record_email_reply(*reply)
                    inbox.uid('store', uid, '+FLAGS', '(\\Seen)')
        if IMPORT_MAILBOX:
            import_booking_mail(inbox, store)


def import_booking_mail(inbox, store):
    status, _ = inbox.select(IMPORT_MAILBOX)
    if status != 'OK':
        return
    status, results = inbox.uid('search', None, 'UNSEEN')
    if status != 'OK':
        return
    for uid in results[0].split()[-50:]:
        status, body = inbox.uid('fetch', uid, '(BODY.PEEK[]<0.262144>)')
        if status != 'OK':
            continue
        raw = next((entry[1] for entry in body if isinstance(entry, tuple)), None)
        if not raw:
            continue
        try:
            queue_reservation(store, raw)
        except (LookupError, UnicodeError, ValueError) as error:
            log.warning('Could not parse a reservation email (%s)', type(error).__name__)
            store.record_import_issue(uid.decode('ascii', errors='replace'),
                                      '예약 정보 자동 인식에 실패했어요. 예약확인서를 직접 불러와 확인해 주세요.')
            inbox.uid('store', uid, '+FLAGS', '(\\Seen)')
            continue
        inbox.uid('store', uid, '+FLAGS', '(\\Seen)')
