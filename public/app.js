(() => {
  const $ = (id) => document.getElementById(id);
  const addressInput = $('address');
  const prefixInput = $('prefix');
  const domainSelect = $('domain');
  const generateBtn = $('generateBtn');
  const customBtn = $('customBtn');
  const refreshBtn = $('refreshBtn');
  const messageList = $('messageList');
  const statusLine = $('statusLine');
  const modal = $('messageModal');
  let activeAddress = '';
  let activeMessageId = '';
  let toastTimer;
  let busy = false;

  function status(text, isError = false) {
    statusLine.textContent = text || '';
    statusLine.classList.toggle('error', isError);
  }
  function toast(text) {
    const node = $('toast');
    node.textContent = text;
    node.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => node.classList.remove('show'), 2100);
  }
  function randomLocal() {
    const chars = 'abcdefghijklmnopqrstuvwxyz0123456789';
    const bytes = new Uint8Array(8);
    crypto.getRandomValues(bytes);
    return Array.from(bytes, value => chars[value % chars.length]).join('');
  }
  function sanitizePrefix(value) {
    return value.toLowerCase().replace(/[^a-z0-9._-]/g, '').replace(/\.{2,}/g, '.').replace(/^[._-]+|[._-]+$/g, '').slice(0, 64).replace(/[._-]+$/g, '');
  }
  function setAddress(value) {
    activeAddress = value;
    addressInput.value = value;
    refreshBtn.disabled = false;
    $('mailboxSub').textContent = value;
    messageList.innerHTML = '<div class="empty-state"><div class="empty-icon"><svg viewBox="0 0 64 64" fill="none"><rect x="9" y="15" width="46" height="34" rx="7" stroke="currentColor" stroke-width="2.5"/><path d="m12 20 20 16 20-16" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"/></svg></div><strong>Inbox is empty for now</strong><span>New messages will appear here when you check.</span></div>';
    $('messageCount').textContent = '0';
    status('Address ready. Check your inbox when you are expecting a message.');
  }
  async function api(path, options = {}) {
    const response = await fetch(path, { ...options, headers: { 'Accept': 'application/json', ...(options.headers || {}) } });
    const type = response.headers.get('content-type') || '';
    const payload = type.includes('application/json') ? await response.json() : { message: await response.text() };
    if (!response.ok) throw new Error(payload.message || payload.error || `Request failed (${response.status})`);
    return payload;
  }
  function emptyState(title, sub) {
    const wrap = document.createElement('div'); wrap.className = 'empty-state';
    const icon = document.createElement('div'); icon.className = 'empty-icon'; icon.textContent = '✉';
    const strong = document.createElement('strong'); strong.textContent = title;
    const span = document.createElement('span'); span.textContent = sub;
    wrap.append(icon, strong, span); return wrap;
  }
  function safeDate(value) {
    const parsed = value ? new Date(value) : null;
    if (!parsed || Number.isNaN(parsed.getTime())) return 'Date unavailable';
    return new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' }).format(parsed);
  }
  function renderMessages(data) {
    const messages = Array.isArray(data.messages) ? data.messages.slice(0, 5) : [];
    $('messageCount').textContent = String(data.count ?? messages.length);
    $('mailboxSub').textContent = activeAddress;
    messageList.replaceChildren();
    if (!messages.length) {
      messageList.append(emptyState('Nothing here yet', data.alias ? `Alias: ${data.alias}` : 'No messages have arrived. Try checking again in a little while.'));
      return;
    }
    for (const mail of messages) {
      const row = document.createElement('button');
      row.type = 'button'; row.className = 'message-item';
      row.setAttribute('aria-label', `Open ${mail.subject || 'message'}`);
      const avatar = document.createElement('span'); avatar.className = 'sender-avatar';
      avatar.textContent = String(mail.from || '?').trim().charAt(0).toUpperCase() || '?';
      const copy = document.createElement('span'); copy.className = 'message-copy';
      const subject = document.createElement('span'); subject.className = 'message-subject';
      if (!mail.seen) { const dot = document.createElement('i'); dot.className = 'unread-dot'; subject.append(dot); }
      const subjectText = document.createElement('span'); subjectText.textContent = mail.subject || '(no subject)'; subject.append(subjectText);
      const sender = document.createElement('span'); sender.className = 'message-sender'; sender.textContent = mail.from || 'Unknown sender';
      copy.append(subject, sender);
      const right = document.createElement('span'); right.className = 'message-right';
      const date = document.createElement('span'); date.className = 'message-date'; date.textContent = safeDate(mail.date);
      right.append(date);
      const attachments = Array.isArray(mail.attachments) ? mail.attachments.length : 0;
      if (attachments) { const badge = document.createElement('span'); badge.className = 'attachment-indicator'; badge.textContent = `↗ ${attachments}`; right.append(badge); }
      row.append(avatar, copy, right);
      row.addEventListener('click', () => openMessage(String(mail.id || '')));
      messageList.append(row);
    }
  }
  async function refreshInbox() {
    if (!activeAddress || busy) return;
    busy = true; refreshBtn.disabled = true; refreshBtn.querySelector('span').textContent = 'Checking…'; status('Checking your mailbox securely…');
    try {
      const data = await api(`/api/mailbox?address=${encodeURIComponent(activeAddress)}`);
      renderMessages(data);
      const n = Number(data.count ?? (data.messages || []).length);
      status(n ? `Updated just now · ${n} message${n === 1 ? '' : 's'} in this inbox.` : 'Updated just now · no new messages yet.');
    } catch (error) { status(error.message, true); }
    finally { busy = false; refreshBtn.disabled = !activeAddress; refreshBtn.querySelector('span').textContent = 'Check inbox'; }
  }
  function htmlToText(source) {
    const doc = new DOMParser().parseFromString(source || '', 'text/html');
    doc.querySelectorAll('script,style,head,title,noscript,svg').forEach(node => node.remove());
    doc.querySelectorAll('a[href]').forEach(a => { const href = a.getAttribute('href'); if (/^https?:\/\//i.test(href || '')) a.append(doc.createTextNode(` (${href})`)); });
    doc.querySelectorAll('br, p, div, li, tr, h1, h2, h3, section, article').forEach(node => node.append(doc.createTextNode('\n')));
    return (doc.body.textContent || '').replace(/[ \t]+\n/g, '\n').replace(/\n{3,}/g, '\n\n').trim();
  }
  function findOtp(subject, body) {
    const terms = '(?:otp|code|pin|passcode|token|verification|verify|security code|login code|sign[- ]in code|2fa|mfa|one[- ]time)';
    const candidates = [];
    for (const text of [subject || '', body || '']) {
      for (const pattern of [new RegExp(`${terms}[^\\d\\n]{0,35}(?<!\\d)(\\d{4,8})(?!\\d)`, 'ig'), new RegExp(`(?<!\\d)(\\d{4,8})(?!\\d)[^\\d\\n]{0,25}${terms}`, 'ig')]) {
        let match;
        while ((match = pattern.exec(text)) !== null) {
          const code = match[1];
          if (!(Number(code) >= 1990 && Number(code) <= 2035) && !candidates.includes(code)) candidates.push(code);
        }
      }
    }
    if (!candidates.length && new RegExp(terms, 'i').test(`${subject} ${body}`)) {
      for (const match of (body || '').matchAll(/(?<![\d/:.])\d{4,8}(?!\d)/g)) {
        if (!(Number(match[0]) >= 1990 && Number(match[0]) <= 2035) && !candidates.includes(match[0])) candidates.push(match[0]);
      }
    }
    return candidates.slice(0, 3);
  }
  function safeLink(raw) {
    try { const url = new URL(raw, 'https://grabmail.io'); return ['https:', 'http:'].includes(url.protocol) ? url.href : ''; } catch { return ''; }
  }
  async function openMessage(id) {
    if (!id || !activeAddress) return;
    status('Opening message…');
    try {
      const data = await api(`/api/message/${encodeURIComponent(id)}?mailbox=${encodeURIComponent(activeAddress)}`);
      activeMessageId = String(data.id ?? id);
      $('modalFrom').textContent = `${data.from || 'Unknown sender'}  →  ${data.to || activeAddress}`;
      $('modalDate').textContent = safeDate(data.date);
      $('modalSubject').textContent = data.subject || '(no subject)';
      const body = String(data.text || '').trim() || htmlToText(data.html || '') || '(No text content)';
      $('modalBody').textContent = body;
      const codes = findOtp(data.subject || '', body);
      const otp = $('otpBanner');
      otp.hidden = !codes.length; otp.textContent = codes.length ? `🔑 Verification code${codes.length > 1 ? 's' : ''}: ${codes.join(' · ')}` : '';
      const attachmentList = $('attachmentList'); attachmentList.replaceChildren();
      for (const attachment of (Array.isArray(data.attachments) ? data.attachments : [])) {
        const item = typeof attachment === 'string' ? { url: attachment } : attachment || {};
        let link = item.url || item.download_url || item.href;
        if (!link && item.id) link = `https://grabmail.io/api/v1/attachment/${encodeURIComponent(item.id)}?mailbox=${encodeURIComponent(data.to || activeAddress)}`;
        link = safeLink(link || ''); if (!link) continue;
        const a = document.createElement('a'); a.className = 'attachment-link'; a.href = link; a.target = '_blank'; a.rel = 'noopener noreferrer';
        const size = Number(item.size); const sizeLabel = size > 0 ? ` · ${size > 1048576 ? `${(size / 1048576).toFixed(1)} MB` : `${Math.round(size / 1024)} KB`}` : '';
        a.textContent = `📎 ${item.filename || item.name || 'Download attachment'}${sizeLabel}${item.content_type || item.mime_type ? ` · ${item.content_type || item.mime_type}` : ''}`;
        attachmentList.append(a);
      }
      modal.hidden = false; document.body.style.overflow = 'hidden'; status('');
    } catch (error) { status(error.message, true); }
  }
  function closeModal() { modal.hidden = true; document.body.style.overflow = ''; }
  async function deleteMessage() {
    if (!activeMessageId || !activeAddress) return;
    const button = $('deleteBtn'); button.disabled = true; button.textContent = 'Deleting…';
    try {
      await api(`/api/message/${encodeURIComponent(activeMessageId)}?mailbox=${encodeURIComponent(activeAddress)}`, { method: 'DELETE' });
      closeModal(); toast('Message deleted'); await refreshInbox();
    } catch (error) { toast(error.message); }
    finally { button.disabled = false; button.textContent = 'Delete message'; }
  }

  generateBtn.addEventListener('click', () => { prefixInput.value = ''; setAddress(`${randomLocal()}@${domainSelect.value}`); toast('Fresh address created'); });
  customBtn.addEventListener('click', () => {
    const prefix = sanitizePrefix(prefixInput.value);
    if (!prefix) { prefixInput.focus(); toast('Enter a valid address prefix'); return; }
    prefixInput.value = prefix; setAddress(`${prefix}@${domainSelect.value}`); toast('Custom address ready');
  });
  prefixInput.addEventListener('keydown', event => { if (event.key === 'Enter') customBtn.click(); });
  refreshBtn.addEventListener('click', refreshInbox);
  $('copyBtn').addEventListener('click', async () => {
    if (!activeAddress) return toast('Create an address first');
    try { await navigator.clipboard.writeText(activeAddress); toast('Email copied to clipboard'); }
    catch { addressInput.select(); document.execCommand('copy'); toast('Email copied to clipboard'); }
  });
  $('closeModal').addEventListener('click', closeModal); $('doneBtn').addEventListener('click', closeModal); $('deleteBtn').addEventListener('click', deleteMessage);
  modal.addEventListener('click', event => { if (event.target.matches('[data-close]')) closeModal(); });
  document.addEventListener('keydown', event => { if (event.key === 'Escape' && !modal.hidden) closeModal(); });

  api('/api/config').then(config => {
    const domains = Array.isArray(config.domains) ? config.domains : ['grabmail.io'];
    domainSelect.replaceChildren(...domains.map(domain => { const option = document.createElement('option'); option.value = domain; option.textContent = domain; return option; }));
    if (domains.includes('bluex.bond')) domainSelect.value = 'bluex.bond';
  }).catch(() => status('Could not load configured domains. Refresh the page to retry.', true));
})();
