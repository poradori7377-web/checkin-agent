const byId = id => document.getElementById(id);
const escape = value => String(value ?? '').replace(/[&<>"']/g, char => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
}[char]));

let accessCode = '';
let capabilities = {mail_enabled: false, email_reply: false, sender: '', reply_provider: 'IMAP', reply_mailbox: ''};
let refreshTimer;

function date(value) {
  return value ? new Date(value).toLocaleString('ko-KR', {dateStyle: 'medium', timeStyle: 'short'}) : '—';
}

function deliveryLabel(value) {
  return ({queued: '발송 대기', sending: '전송 중', sent: '전송됨', unknown: '전송 결과 확인 필요', manual: '직접 전송 필요'})[value] || value || '상태 없음';
}

function confirmationLabel(item) {
  if (item.confirmation_status === 'confirmed') return '숙소 예약 확인 완료';
  if (item.confirmation_status === 'missing') return '숙소에서 예약을 찾지 못함';
  if (item.confirmation_status === 'unavailable') return '요청한 시간에 입실 어려움';
  if (item.reply_received) return '답변 도착 · 예약 확인 미완료';
  return '숙소 답변 대기';
}

function renderCapabilities() {
  const items = [
    {title: '발송 메일함', ready: capabilities.mail_enabled,
      detail: capabilities.mail_enabled ? `SMTP 연결됨${capabilities.sender ? ` · ${capabilities.sender}` : ''}` : 'SMTP 설정 필요'},
    {title: '회신 받은편지함', ready: capabilities.email_reply,
      detail: capabilities.email_reply ? `${capabilities.reply_provider} IMAP 연결됨 · 15초 간격으로 자동 확인` : 'IMAP 설정 필요'},
  ];
  byId('mail-capabilities').innerHTML = items.map(item =>
    `<div class="mail-status ${item.ready ? 'ready' : 'off'}"><strong>${item.title}</strong><span>${escape(item.detail)}</span></div>`
  ).join('');
  byId('refresh-mail').disabled = !capabilities.email_reply || !accessCode;
  if (!capabilities.mail_enabled || !capabilities.email_reply) {
    byId('mail-help').textContent = '발송과 회신 확인에 사용할 계정의 SMTP·IMAP을 로컬 .env에 연결하세요.';
  } else {
    byId('mail-help').textContent = 'SMTP 전송 성공은 숙소의 확인 완료가 아닙니다. 회신이 도착하면 본문과 확인 결과가 여기에 표시됩니다.';
  }
}

function renderItems(items) {
  if (!items.length) {
    byId('mail-list').innerHTML = '<div class="card mail-empty">아직 실제 발송한 확인 요청이 없습니다. 예약 화면에서 요청을 보내면 이 창에 표시됩니다.</div>';
    return;
  }
  byId('mail-list').innerHTML = items.map(item => {
    const sendBadge = `<span class="mail-badge ${item.delivery === 'sent' ? '' : 'problem'}">${escape(deliveryLabel(item.delivery))}</span>`;
    const replyBadge = item.reply_received
      ? `<span class="mail-badge received">회신 도착 · ${escape(confirmationLabel(item))}</span>`
      : `<span class="mail-badge waiting">${escape(confirmationLabel(item))}</span>`;
    const followup = item.followup_delivery === 'sent'
      ? `<p class="notice">답변이 없어 재요청을 보냈어요 · ${escape(date(item.followup_sent_at))}</p>` : '';
    const reply = item.reply_received
      ? `<section class="mail-reply"><strong>받은 회신 · ${escape(date(item.reply_at))}</strong><p>${escape(item.reply_body)}</p></section>`
      : '<section class="mail-reply"><strong>받은 회신</strong><p>아직 회신이 도착하지 않았습니다. 연결된 받은편지함을 자동 확인하고 있어요.</p></section>';
    return `<article class="card mail-item">
      <div class="mail-item-head"><div><h2>${escape(item.property_name)}</h2><p class="recipient">받는 주소 · ${escape(item.property_email)}</p></div><div>${sendBadge} ${replyBadge}</div></div>
      <dl class="facts">${fact('투숙객', item.guest)}${fact('예약번호', item.reference)}${fact('입실일', item.check_in)}${fact('최초 발송', date(item.delivery_sent_at))}</dl>
      ${followup}${reply}
      <details class="mail-body"><summary>보낸 메일 내용 보기 · ${escape(item.outgoing_subject)}</summary><pre>${escape(item.outgoing_body)}</pre></details>
    </article>`;
  }).join('');
}

function fact(label, value) {
  return `<div><dt>${escape(label)}</dt><dd>${escape(value || '—')}</dd></div>`;
}

async function request(url, method = 'GET') {
  const response = await fetch(url, {method, headers: {Authorization: `Bearer ${accessCode}`}});
  const result = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(result.error || `요청 실패 (${response.status})`);
  return result;
}

async function load(refresh = false) {
  const result = await request(refresh ? '/api/mailbox/refresh' : '/api/mailbox', refresh ? 'POST' : 'GET');
  capabilities = result;
  renderCapabilities();
  renderItems(result.items || []);
}

function announce(message) {
  const toast = byId('toast');
  toast.textContent = message;
  toast.hidden = false;
  clearTimeout(announce.timer);
  announce.timer = setTimeout(() => { toast.hidden = true; }, 5000);
}

async function connect() {
  accessCode = byId('mail-token').value.trim();
  if (!accessCode) {
    announce('서비스 연결 코드를 입력해 주세요.');
    return;
  }
  try {
    await load();
    byId('refresh-mail').disabled = !capabilities.email_reply;
    clearInterval(refreshTimer);
    refreshTimer = setInterval(() => load().catch(() => {}), 15000);
  } catch (error) {
    announce(error.message);
  }
}

byId('open-mailbox').addEventListener('click', connect);
byId('mail-token').addEventListener('keydown', event => {
  if (event.key === 'Enter') connect();
});
byId('refresh-mail').addEventListener('click', async event => {
  const button = event.currentTarget;
  button.disabled = true;
  try {
    await load(true);
    announce('받은편지함을 확인했어요.');
  } catch (error) {
    announce(error.message);
  } finally {
    button.disabled = !capabilities.email_reply || !accessCode;
  }
});

fetch('/api/capabilities').then(response => response.json()).then(data => {
  capabilities = data;
  renderCapabilities();
}).catch(() => renderCapabilities());
