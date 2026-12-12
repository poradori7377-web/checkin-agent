import asyncio
import hmac
import imaplib
import json
import logging
import os
import re
import secrets
from contextlib import asynccontextmanager
from email.message import EmailMessage
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel, Field, ValidationError
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route
from starlette.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / '.env')

from booking import BookingIntent, Delivery, Reservation, Store, pdf_text, sample_text, view
from mail_delivery import (IMPORT_MAILBOX, IMAP_HOST, IMAP_READY, IMAP_USER, LOCAL_MAIL_TEST, MAIL_READY, collect_replies,
                           MAIL_FROM, confirmation_message_id, followup_message_id, request_email,
                           send, send_next, test_email)
from reservation_mail import booking_key, parse_reservation_email, reservation_from_text


ORIGIN = os.getenv('PUBLIC_BASE_URL', 'http://127.0.0.1:8765').rstrip('/')
origin = urlsplit(ORIGIN)
if origin.scheme not in ('http', 'https') or not origin.hostname or origin.path or origin.query or origin.fragment or origin.username:
    raise ValueError('PUBLIC_BASE_URL에는 스킴과 호스트만 지정해 주세요.')
HOSTNAME = origin.hostname
SEND_TOKEN = os.getenv('CHECKIN_SEND_TOKEN', '')
JUDGE_ONLY = os.getenv('CHECKIN_JUDGE_ONLY') == '1'
ALLOWED_ORIGINS = list({ORIGIN, *(item.strip().rstrip('/') for item in os.getenv('CHECKIN_ALLOWED_ORIGINS', '').split(',') if item.strip())})
ALLOWED_HOSTS = list({HOSTNAME, '127.0.0.1', 'localhost', *[item.strip() for item in os.getenv('CHECKIN_ALLOWED_HOSTS', '').split(',') if item.strip()]})
if LOCAL_MAIL_TEST and HOSTNAME != '127.0.0.1' and not (JUDGE_ONLY and origin.scheme == 'https'):
    raise ValueError('테스트 메일 화면은 로컬 주소에서만 제공해요.')
if JUDGE_ONLY and not (LOCAL_MAIL_TEST and MAIL_READY and IMAP_READY and IMPORT_MAILBOX):
    raise ValueError('심사용 테스트 메일함 설정을 확인해 주세요.')
MAIL_ENABLED = bool(not JUDGE_ONLY and MAIL_READY and SEND_TOKEN and (origin.scheme == 'https' or LOCAL_MAIL_TEST))
log = logging.getLogger(__name__)
store = Store(os.getenv('CHECKIN_DB', ROOT / 'checkin.sqlite3'))
mcp = FastMCP('체크인 안심비서', stateless_http=True, json_response=True,
              transport_security=TransportSecuritySettings(
                  enable_dns_rebinding_protection=not JUDGE_ONLY,
                  allowed_hosts=list({origin.netloc, *ALLOWED_HOSTS, *(f'{host}:*' for host in ALLOWED_HOSTS)}),
                  allowed_origins=ALLOWED_ORIGINS,
              ))


class TravelerState(BaseModel):
    booking: Reservation
    status: Literal['pending', 'confirmed', 'missing', 'unavailable', 'replied']
    reason: str
    reply_at: str | None
    passport: Literal['none', 'onsite', 'online', 'submitted', 'received']
    demo: bool
    traveler_url: str
    host_url: str | None = None
    request_message: str
    follow_up: str | None = None
    delivery: str
    followup_delivery: Literal['none', 'sending', 'sent', 'unknown', 'cancelled'] = 'none'
    followup_sent_at: str | None = None
    notification: str
    property_email: str
    reply_precheckin_url: str | None = None
    precheckin_completed_at: str | None = None
    confirmation: str
    delivery_explainer: str
    consented_at: str | None = None


def approved_delivery(delivery, demo, request, consent_granted=False):
    if demo:
        return None
    if not consent_granted:
        raise PermissionError('예약 시 체크인 안심비서 사용에 동의한 경우에만 발송할 수 있어요.')
    if delivery is None or not delivery.property_email:
        raise ValueError('숙소 공식 이메일 주소를 확인해 주세요.')
    if not MAIL_ENABLED:
        raise ValueError('실제 이메일 발송은 아직 연결되지 않았어요. 샘플로 발송과 회신을 체험해 주세요.')
    if not has_mail_access(request):
        raise PermissionError('이메일 발송 권한을 확인해 주세요.')
    if LOCAL_MAIL_TEST and (not test_email(delivery.property_email) or
                            delivery.traveler_email and not test_email(delivery.traveler_email)):
        raise ValueError('테스트 메일은 checkin.test 주소로만 보낼 수 있어요.')
    return delivery


def has_mail_access(request):
    match = re.fullmatch(r'Bearer\s+([^\s]+)', request.headers.get('authorization', ''), re.I)
    supplied = match.group(1) if match else ''
    return bool(SEND_TOKEN and hmac.compare_digest(supplied.encode(), SEND_TOKEN.encode()))


def require_judge_mode():
    if not JUDGE_ONLY:
        raise ValueError('심사용 배포에서만 실행할 수 있어요.')


if JUDGE_ONLY:
    @mcp.tool()
    async def start_judge_trial(consent_granted: bool) -> dict[str, str]:
        """가상 구매 시 사용자가 동의한 경우에만 심사 예약 이벤트를 만들고 테스트 메일함으로 전달한다."""
        if not consent_granted:
            raise PermissionError('사용자가 예약 후 확인 추적에 동의하지 않았어요.')
        token = secrets.token_urlsafe(24)
        template = sample_text()
        reference = reservation_from_text(template)['reference']
        reservation_text = template.replace(reference, f'JUDGE-{token[:12]}')
        booking = reservation_from_text(reservation_text)
        intent = BookingIntent.model_validate({**{key: booking[key] for key in ('property_name', 'guest', 'check_in', 'check_out')},
                                                'traveler_email': 'guest@checkin.test'})
        consent = store.authorize_booking_monitoring(intent, True)
        store.register_judge_trial(token, booking_key(booking['property_name'], booking['reference'], booking['check_in']),
                                   consent['consent_token'], int(os.getenv('CHECKIN_JUDGE_MAX_TRIALS', '100')))
        message = EmailMessage()
        message['From'] = 'booking@checkin.test'
        message['To'] = 'agent@checkin.test'
        message['Subject'] = '심사용 일본 숙소 예약확인서'
        message.set_content(reservation_text)
        await run_in_threadpool(send, message)
        await run_in_threadpool(collect_replies, store)
        trial = store.judge_trial(token)
        if trial['traveler']:
            row = store.read(trial['traveler'], 'traveler')
            for _ in range(60):
                if row['delivery'] in ('sent', 'unknown', 'manual'):
                    break
                if row['delivery'] == 'queued':
                    await run_in_threadpool(send_next, store, ORIGIN, 'delivery', trial['traveler'])
                await asyncio.sleep(0.1)
                row = store.read(trial['traveler'], 'traveler')
            if row['delivery'] == 'sent':
                await run_in_threadpool(store.age_judge_trial_for_reminder, token)
                await run_in_threadpool(send_next, store, ORIGIN, 'followup', trial['traveler'])
                row = store.read(trial['traveler'], 'traveler')
            stage = 'reminder_sent_after_simulated_silence' if row.get('followup_delivery') == 'sent' else row['delivery']
            return {'trial_token': token, 'stage': stage}
        return {'trial_token': token, 'stage': 'booking_mail_pending'}

    @mcp.tool()
    async def read_judge_trial(trial_token: str) -> dict:
        """이번 체험에서 자동으로 추출한 예약이나 확인 요청 상태와 테스트 알림 발송 결과를 읽는다."""
        trial = store.judge_trial(trial_token)
        if not trial['booking']:
            await run_in_threadpool(collect_replies, store)
            trial = store.judge_trial(trial_token)
        if trial['traveler']:
            row = store.read(trial['traveler'], 'traveler')
            if row['delivery'] == 'queued':
                await run_in_threadpool(send_next, store, ORIGIN, 'delivery', trial['traveler'])
                row = store.read(trial['traveler'], 'traveler')
            result = view(row, 'traveler', ORIGIN, include_demo_host_link=False)
            for key in ('host_url', 'traveler_url', 'request_message', 'follow_up'):
                if key != 'follow_up' or result['status'] == 'pending':
                    result.pop(key, None)
            return {'stage': 'checkin_requested', **result}
        if trial['booking']:
            return {'stage': 'booking_imported', 'booking': json.loads(trial['booking'])}
        return {'stage': 'booking_mail_pending'}

    @mcp.tool()
    async def reply_as_test_hotel(trial_token: str, outcome: Literal['replied', 'confirmed', 'missing', 'unavailable']) -> dict[str, str]:
        """심사위원이 고른 일반 회신·입실 가능·예약 누락을 테스트 숙소의 답장 메일로 전송한다."""
        trial = store.judge_trial(trial_token)
        if not trial['traveler']:
            raise ValueError('먼저 예약 확인 메일을 보내 주세요.')
        row = store.read(trial['traveler'], 'traveler')
        if row['delivery'] != 'sent' or row['status'] != 'pending':
            raise ValueError('확인 메일 전송 완료와 회신 대기 상태를 먼저 확인해 주세요.')
        message = EmailMessage()
        message['From'] = 'hotel@checkin.test'
        message['To'] = 'agent@checkin.test'
        message['Subject'] = 'Re: 宿泊予約の確認のお願い'
        message['In-Reply-To'] = (followup_message_id(row['mail_ref'])
                                  if row.get('followup_delivery') == 'sent' else confirmation_message_id(row['mail_ref']))
        if outcome == 'confirmed':
            booking = Reservation.model_validate_json(row['booking'])
            reference = booking.hotel_reference or booking.reference
            reply_text = f'予約確認完了\n予約番号: {reference}\nチェックイン: {booking.check_in.isoformat()}\n23:00の到着を承知しました。'
        else:
            reply_text = {'replied': '確認してからご連絡します。',
                          'missing': '予約が見つかりません。',
                          'unavailable': 'チェックイン不可\n予約は確認しましたが、23:00のチェックインには対応できません。'}[outcome]
        message.set_content(reply_text)
        await run_in_threadpool(send, message)
        await run_in_threadpool(collect_replies, store)
        await run_in_threadpool(send_next, store, ORIGIN, 'notification', row['traveler'])
        updated = store.read(row['traveler'], 'traveler')
        return {'status': view(updated, 'traveler')['status'], 'followup_delivery': updated.get('followup_delivery', 'none'),
                'notification': updated['notification']}


if not JUDGE_ONLY:
    @mcp.tool()
    def authorize_booking_monitoring(intent: BookingIntent, consent_granted: bool) -> dict[str, str]:
        """사용자가 구매 시 동의한 숙소·투숙객·입퇴실 일정을 등록한다. 예약확인 메일이 오면 일치하는 동의를 찾아 자동으로 요청을 보낸다."""
        return store.authorize_booking_monitoring(intent, consent_granted)


    @mcp.tool()
    def get_booking_monitoring_status(consent_token: str) -> dict:
        """예약 시 받은 동의 토큰으로 예약 메일 수신과 숙소 답변 추적 상태를 확인한다."""
        consent = store.booking_consent(consent_token)
        if consent['traveler']:
            return {'stage': 'monitoring', **view(store.read(consent['traveler'], 'traveler'), 'traveler', ORIGIN,
                                                   include_demo_host_link=False)}
        if consent['status'] == 'booking_received':
            return {'stage': 'booking_received_contact_unverified', 'booking': json.loads(consent['booking'])}
        if consent['status'] == 'ambiguous_match':
            return {'stage': 'booking_match_needs_confirmation', 'booking': json.loads(consent['booking'])}
        if consent['status'] == 'expired':
            return {'stage': 'consent_expired'}
        return {'stage': 'awaiting_booking_confirmation_email', 'expires_at': consent['expires_at']}


    @mcp.tool()
    def get_demo_reservation() -> str:
        """시연용 가상 여행 예약확인서. 실명이나 실제 여권 정보가 없다."""
        return sample_text()


    @mcp.tool(structured_output=True)
    def create_checkin_request(booking: Reservation, consent_granted: bool, demo: bool = False,
                               delivery: Delivery | None = None) -> TravelerState:
        """예약 시 사용자가 동의한 예약만 숙소에 확인 요청을 보낸다. 동의 범위는 필수 예약 정보 전송과 회신 추적이며, 실제 발송에는 숙소 이메일 및 인증된 MCP 연결이 필요하다."""
        checked = approved_delivery(delivery, demo, mcp.get_context().request_context.request, consent_granted)
        return TravelerState.model_validate(view(store.create(booking, demo, checked, consent_granted), 'traveler', ORIGIN,
                                                  include_demo_host_link=False))


    @mcp.tool(structured_output=True)
    def check_request_status(traveler_token: str) -> TravelerState:
        """여행객 상태 링크의 마지막 토큰으로 숙소 회신, 사전 체크인 링크와 요청 상태를 읽는다."""
        return TravelerState.model_validate(view(store.read(traveler_token, 'traveler'), 'traveler', ORIGIN,
                                                  include_demo_host_link=False))


class CreateRequest(BaseModel):
    booking: Reservation
    demo: bool = False
    consent_granted: bool = False
    delivery: Delivery | None = None


class HostReply(BaseModel):
    status: Literal['confirmed', 'missing', 'unavailable', 'replied']
    reason: str = Field(default='', max_length=500)
    passport: Literal['none', 'onsite', 'online'] = 'none'


async def payload(request, max_bytes):
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > max_bytes:
            raise ValueError('입력 크기가 너무 커요.')
        data.extend(chunk)
    return bytes(data)


async def page(request):
    return FileResponse(ROOT / 'static' / 'index.html')


async def healthz(request):
    return JSONResponse({'status': 'ok'})


async def sample(request):
    return JSONResponse({'text': sample_text()})


async def capabilities(request):
    return JSONResponse({'mail_enabled': MAIL_ENABLED, 'email_reply': IMAP_READY,
                         'import_enabled': bool(IMAP_READY and IMPORT_MAILBOX and SEND_TOKEN),
                         'reply_mailbox': IMAP_USER if IMAP_READY else '',
                         'reply_provider': ('Naver' if 'naver' in IMAP_HOST.lower() else
                                            'Gmail' if 'gmail' in IMAP_HOST.lower() else 'IMAP'),
                         'mail_test': LOCAL_MAIL_TEST})


def mailbox_payload():
    rows = []
    for row in store.mailbox_requests():
        booking = Reservation.model_validate_json(row['booking']).model_dump(mode='json')
        latest_kind = 'followup' if row.get('followup_delivery') == 'sent' else 'delivery'
        outgoing = request_email(row, ORIGIN, latest_kind)
        rows.append({
            'property_name': booking['property_name'], 'guest': booking['guest'],
            'reference': booking['reference'], 'check_in': booking['check_in'],
            'check_out': booking['check_out'], 'property_email': row['property_email'],
            'traveler_email': row['traveler_email'], 'created_at': row['created_at'],
            'status': row['status'], 'delivery': row['delivery'],
            'delivery_sent_at': row['delivery_sent_at'] or None,
            'followup_delivery': row['followup_delivery'],
            'followup_sent_at': row['followup_sent_at'] or None,
            'reply_received': bool(row['email_reply']), 'reply_body': row['email_reply'],
            'reply_at': row['replied_at'] or None, 'confirmation_status': row['status'],
            'outgoing_subject': str(outgoing['Subject'] or ''),
            'outgoing_body': outgoing.get_content(),
        })
    return {'mail_enabled': MAIL_ENABLED, 'email_reply': IMAP_READY,
            'sender': MAIL_FROM if MAIL_READY else '',
            'reply_mailbox': IMAP_USER if IMAP_READY else '',
            'reply_provider': ('Naver' if 'naver' in IMAP_HOST.lower() else
                               'Gmail' if 'gmail' in IMAP_HOST.lower() else 'IMAP'),
            'items': rows}


async def mailbox(request):
    if not has_mail_access(request):
        raise PermissionError('메일함 연결 코드를 확인해 주세요.')
    return JSONResponse(mailbox_payload())


async def mailbox_refresh(request):
    if not has_mail_access(request):
        raise PermissionError('메일함 연결 코드를 확인해 주세요.')
    if not IMAP_READY:
        raise ValueError('회신을 확인할 받은편지함이 연결되지 않았어요. IMAP 설정을 먼저 해 주세요.')
    try:
        await run_in_threadpool(collect_replies, store)
    except Exception as error:
        log.exception('Could not refresh the reply mailbox (%s)', type(error).__name__)
        raise RuntimeError('메일함에 연결하지 못했어요. IMAP 서버와 앱 비밀번호 설정을 확인해 주세요.') from error
    return JSONResponse(mailbox_payload())


async def imported(request):
    if JUDGE_ONLY:
        raise PermissionError('심사 모드에서는 예약 메일 가져오기를 사용할 수 없어요.')
    if not has_mail_access(request):
        raise PermissionError('메일함 연결 코드를 확인해 주세요.')
    bookings = []
    for row in store.imported_reservations():
        booking = row['booking']
        automation = row['automation']
        if automation:
            automation['traveler_url'] = f"{ORIGIN}/check/{automation.pop('traveler_token')}"
        bookings.append({'booking': booking, 'automation': automation})
    return JSONResponse({'bookings': bookings, 'issues': store.import_issues()})


async def parse(request):
    if JUDGE_ONLY:
        raise PermissionError('심사 모드에서는 전용 체험 도구만 사용할 수 있어요.')
    content_type = request.headers.get('content-type', '').split(';')[0]
    is_pdf = content_type == 'application/pdf'
    is_eml = content_type == 'message/rfc822'
    data = await payload(request, 12_000_000 if is_eml else 2_000_000 if is_pdf else 48_000)
    if is_eml:
        try:
            return JSONResponse({'booking': await run_in_threadpool(parse_reservation_email, data)})
        except (LookupError, UnicodeError, ValueError) as error:
            raise ValueError('예약확인 메일의 본문을 읽을 수 없어요.') from error
    text = await run_in_threadpool(pdf_text, data) if is_pdf else data.decode('utf-8')
    if not text.strip():
        raise ValueError('예약확인서 내용을 입력해 주세요.')
    return JSONResponse({'booking': reservation_from_text(text)})


async def create(request):
    if JUDGE_ONLY:
        raise PermissionError('심사 모드에서는 전용 체험 도구만 사용할 수 있어요.')
    data = CreateRequest.model_validate_json(await payload(request, 16_384))
    delivery = approved_delivery(data.delivery, data.demo, request, data.consent_granted)
    row = store.create(data.booking, data.demo, delivery, data.consent_granted and not data.demo)
    return JSONResponse(view(row, 'traveler', ORIGIN), status_code=201)


async def request_state(request):
    role, token = request.path_params['role'], request.path_params['token']
    if not re.fullmatch(r'[\w-]{32}', token, re.ASCII):
        raise LookupError('요청을 찾을 수 없어요. 링크를 확인해 주세요.')
    return role, token


async def status(request):
    role, token = await request_state(request)
    return JSONResponse(view(store.read(token, role), role, ORIGIN))


async def reply(request):
    if JUDGE_ONLY:
        raise PermissionError('심사 모드에서는 전용 체험 도구만 사용할 수 있어요.')
    data = HostReply.model_validate_json(await payload(request, 4096))
    if data.status == 'replied' and not data.reason.strip():
        raise ValueError('회신 내용을 입력해 주세요.')
    row = store.reply(request.path_params['token'], data.status, data.reason.strip(), data.passport)
    return JSONResponse(view(row, 'host'))


async def passport(request):
    if JUDGE_ONLY:
        raise PermissionError('심사 모드에서는 전용 체험 도구만 사용할 수 있어요.')
    role, token = await request_state(request)
    return JSONResponse(view(store.passport_step(token, role), role, ORIGIN))


async def precheckin_complete(request):
    if JUDGE_ONLY:
        raise PermissionError('심사 모드에서는 심사 체험 상태를 변경할 수 없어요.')
    role, token = await request_state(request)
    if role != 'traveler':
        raise PermissionError('여행객 상태 링크에서만 등록 완료를 표시할 수 있어요.')
    return JSONResponse(view(store.complete_precheckin(token), role, ORIGIN))


async def safe_errors(request, error):
    if isinstance(error, ValidationError):
        return JSONResponse({'error': '예약 정보의 필수 항목과 입력 형식을 확인해 주세요.'}, 422)
    code = 404 if isinstance(error, LookupError) else 409 if isinstance(error, RuntimeError) else 403 if isinstance(error, PermissionError) else 400
    return JSONResponse({'error': str(error)}, code)


class PrivacyHeaders(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        source = request.headers.get('origin')
        request_origin = f'{request.url.scheme}://{request.url.netloc}'
        if request.method == 'POST' and source and source.rstrip('/') not in (*ALLOWED_ORIGINS, request_origin):
            return JSONResponse({'error': '요청 출처를 확인해 주세요.'}, 403)
        response = await call_next(request)
        response.headers['Cache-Control'] = 'no-store'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Content-Security-Policy'] = "default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'"
        return response


mcp_app = mcp.streamable_http_app()


async def mail_worker():
    loop = asyncio.get_running_loop()
    next_collection = 0
    while True:
        try:
            if MAIL_READY and (SEND_TOKEN or JUDGE_ONLY):
                await run_in_threadpool(send_next, store, ORIGIN, 'delivery')
                await run_in_threadpool(send_next, store, ORIGIN, 'followup')
                await run_in_threadpool(send_next, store, ORIGIN, 'notification')
            if IMAP_READY and loop.time() >= next_collection:
                next_collection = loop.time() + 15
                await run_in_threadpool(collect_replies, store)
        except Exception as error:
            log.exception('Mail worker iteration failed (%s)', type(error).__name__)
        await asyncio.sleep(2)


@asynccontextmanager
async def lifespan(app):
    async with mcp.session_manager.run():
        if MAIL_READY:
            store.recover_interrupted_mail()
        worker = asyncio.create_task(mail_worker()) if MAIL_READY or IMAP_READY else None
        try:
            yield
        finally:
            if worker:
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)


app = Starlette(routes=[
    Route('/healthz', healthz),
    Route('/', page), Route('/mail', lambda request: FileResponse(ROOT / 'static' / 'mailbox.html')),
    Route('/check/{token}', page), Route('/host/{token}', page),
    Route('/api/sample', sample), Route('/api/capabilities', capabilities), Route('/api/imported', imported),
    Route('/api/mailbox', mailbox), Route('/api/mailbox/refresh', mailbox_refresh, methods=['POST']),
    Route('/api/parse', parse, methods=['POST']),
    Route('/api/requests', create, methods=['POST']),
    Route('/api/{role}/{token}', status),
    Route('/api/host/{token}/reply', reply, methods=['POST']),
    Route('/api/traveler/{token}/precheckin-complete', precheckin_complete, methods=['POST']),
    Route('/api/{role}/{token}/passport', passport, methods=['POST']),
    *mcp_app.routes,
], lifespan=lifespan, exception_handlers={
    ValueError: safe_errors, ValidationError: safe_errors, LookupError: safe_errors,
    RuntimeError: safe_errors, PermissionError: safe_errors,
})
app.mount('/static', StaticFiles(directory=ROOT / 'static'))
app.add_middleware(PrivacyHeaders)
app.add_middleware(CORSMiddleware, allow_origins=ALLOWED_ORIGINS, allow_methods=['GET', 'POST', 'OPTIONS'],
                   allow_headers=['Authorization', 'Content-Type'], allow_credentials=False)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=['*'] if JUDGE_ONLY else ALLOWED_HOSTS)
