const DEFAULT_CONFIG = {
  googleClientId: '287778248790-0nudk74mgtjuk9qrpkcevssqb4ug8vm7.apps.googleusercontent.com',
  catalogUrl: 'http://localhost:7071/api',
  orderUrl: 'http://localhost:7072/api',
  paymentUrl: 'http://localhost:7073/api',
  notifUrl: 'http://localhost:7074/api',
};

const state = {
  config: loadConfig(),
  idToken: localStorage.getItem('ec_google_token') || null,
  user: null,
  products: [],
  activeCategory: 'All',
  cart: JSON.parse(localStorage.getItem('ec_cart') || '[]'),
  traces: [],
};

// -------------------- Utilities --------------------
function loadConfig() {
  try {
    return { ...DEFAULT_CONFIG, ...JSON.parse(localStorage.getItem('ec_config') || '{}') };
  } catch {
    return { ...DEFAULT_CONFIG };
  }
}

function escapeHtml(str) {
  return String(str ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
}

function formatNGN(kobo) {
  return '₦' + (Number(kobo || 0) / 100).toLocaleString('en-NG', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
}

function showToast(message, type = 'info') {
  const colors = {
    success: 'border-emerald-200 bg-emerald-50/95 text-emerald-900',
    error: 'border-rose-200 bg-rose-50/95 text-rose-900',
    info: 'border-indigo-200 bg-white/95 text-slate-800',
  };
  const el = document.createElement('div');
  el.className = `pointer-events-auto animate-toast-slide px-4 py-3 rounded-xl border shadow-lg text-xs font-semibold backdrop-blur-md ${colors[type] || colors.info}`;
  el.textContent = message;
  document.getElementById('toastContainer').appendChild(el);
  setTimeout(() => {
    el.style.transition = 'opacity 0.25s ease, transform 0.25s ease';
    el.style.opacity = '0';
    el.style.transform = 'translateX(16px)';
    setTimeout(() => el.remove(), 260);
  }, 4200);
}

// -------------------- Telemetry & API Client --------------------
async function apiCall(baseUrl, path, { method = 'GET', body = null, auth = true, extraHeaders = {} } = {}) {
  const url = `${baseUrl.replace(/\/$/, '')}${path}`;
  const correlationId = crypto.randomUUID();
  const headers = {
    'X-Correlation-Id': correlationId,
    ...extraHeaders,
  };
  if (body !== null) headers['Content-Type'] = 'application/json';
  if (auth && state.idToken) headers['Authorization'] = `Bearer ${state.idToken}`;

  const started = performance.now();
  let status = 0;
  let data = null;

  try {
    const res = await fetch(url, {
      method,
      headers,
      body: body !== null ? JSON.stringify(body) : undefined,
    });
    status = res.status;
    const text = await res.text();
    try { data = text ? JSON.parse(text) : {}; } catch { data = { raw: text }; }
    const ms = Math.round(performance.now() - started);
    recordTrace({ method, url, status, ms, correlationId, data });
    if (!res.ok) {
      const errMsg = data?.detail || data?.title || `HTTP ${status}`;
      throw new Error(errMsg);
    }
    return data;
  } catch (err) {
    if (status === 0) {
      const ms = Math.round(performance.now() - started);
      recordTrace({ method, url, status: 'ERR', ms, correlationId, data: { error: err.message } });
    }
    throw err;
  }
}

function recordTrace(trace) {
  state.traces.unshift(trace);
  if (state.traces.length > 30) state.traces.pop();
  renderTraces();
  inspectTrace(0);
}

function renderTraces() {
  const list = document.getElementById('traceList');
  if (!state.traces.length) {
    list.innerHTML = '<div class="p-4 text-xs text-slate-400">No requests recorded yet.</div>';
    return;
  }
  list.innerHTML = state.traces.map((t, idx) => {
    const ok = t.status >= 200 && t.status < 300;
    const badge = ok
      ? 'bg-emerald-100 text-emerald-700'
      : 'bg-rose-100 text-rose-700';
    return `
      <button onclick="inspectTrace(${idx})" class="w-full text-left px-4 py-2.5 hover:bg-indigo-50/60 transition flex items-center justify-between gap-2 animate-fade-slide-up">
        <div class="truncate">
          <span class="font-mono text-[11px] font-bold text-indigo-600 mr-1.5">${escapeHtml(t.method)}</span>
          <span class="text-xs text-slate-700 font-mono">${escapeHtml(new URL(t.url).pathname)}</span>
        </div>
        <div class="flex items-center gap-2 shrink-0">
          <span class="text-[11px] text-slate-400 font-mono">${t.ms}ms</span>
          <span class="px-1.5 py-0.5 rounded text-[11px] font-mono font-bold ${badge}">${t.status}</span>
        </div>
      </button>
    `;
  }).join('');
}

window.inspectTrace = function (idx) {
  const t = state.traces[idx];
  if (!t) return;
  document.getElementById('traceMeta').textContent =
    `${t.method} ${t.url}  |  Status: ${t.status}  |  ${t.ms}ms  |  Correlation-Id: ${t.correlationId}`;
  document.getElementById('tracePayload').textContent = JSON.stringify(t.data, null, 2);
};

// -------------------- Google OIDC Digital Pass --------------------
function decodeJwtPayload(token) {
  try {
    const base64 = token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/');
    return JSON.parse(atob(base64));
  } catch {
    return null;
  }
}

function initGoogleAuth() {
  if (!window.google?.accounts?.id) return;
  const cid = state.config.googleClientId;
  if (!cid || cid.startsWith('YOUR_GOOGLE')) {
    document.getElementById('googleSignInSlot').innerHTML =
      '<button onclick="openSettings()" class="btn-press px-3 py-1.5 rounded-xl bg-amber-50 border border-amber-200 text-amber-800 text-xs font-semibold hover:bg-amber-100 transition">Set Google Client ID</button>';
    return;
  }
  window.google.accounts.id.initialize({
    client_id: cid,
    callback: (response) => {
      state.idToken = response.credential;
      localStorage.setItem('ec_google_token', response.credential);
      syncUserFromToken();
      verifyDigitalPass();
      showToast('Google Digital Pass issued & verified!', 'success');
    },
  });
  window.google.accounts.id.renderButton(document.getElementById('googleSignInSlot'), {
    theme: 'outline',
    size: 'medium',
    shape: 'pill',
  });
}

function syncUserFromToken() {
  const slot = document.getElementById('googleSignInSlot');
  const chip = document.getElementById('userChip');
  if (!state.idToken) {
    slot.classList.remove('hidden');
    chip.classList.add('hidden');
    chip.classList.remove('flex');
    state.user = null;
    return;
  }
  const claims = decodeJwtPayload(state.idToken);
  if (!claims || (claims.exp && claims.exp * 1000 < Date.now())) {
    logout();
    return;
  }
  state.user = claims;
  slot.classList.add('hidden');
  chip.classList.remove('hidden');
  chip.classList.add('flex');
  document.getElementById('userAvatar').src = claims.picture || '';
  document.getElementById('userName').textContent = claims.name || claims.email;
  document.getElementById('userRole').textContent = 'Google OIDC Pass';
}

function logout() {
  state.idToken = null;
  state.user = null;
  localStorage.removeItem('ec_google_token');
  syncUserFromToken();
  document.getElementById('digitalPassOutput').textContent = 'Signed out.';
  initGoogleAuth();
}

async function verifyDigitalPass() {
  if (!state.idToken) return showToast('Sign in with Google first.', 'error');
  try {
    const data = await apiCall(state.config.orderUrl, '/v1/auth/me');
    document.getElementById('userRole').textContent = data.digital_pass.role;
    document.getElementById('digitalPassOutput').textContent = JSON.stringify(data, null, 2);
  } catch (err) {
    showToast(`Digital Pass verification failed: ${err.message}`, 'error');
  }
}

// -------------------- Health Mesh --------------------
async function pingAllServices() {
  const services = [
    { name: 'catalog', url: state.config.catalogUrl },
    { name: 'order', url: state.config.orderUrl },
    { name: 'payment', url: state.config.paymentUrl },
    { name: 'notif', url: state.config.notifUrl },
  ];
  const container = document.getElementById('healthBadges');
  container.innerHTML = services.map(s =>
    `<span class="px-2.5 py-0.5 rounded-md bg-slate-100 border border-slate-200 text-slate-400 font-mono">${s.name}: ...</span>`
  ).join('');

  const results = await Promise.all(services.map(async (s) => {
    const t0 = performance.now();
    try {
      const res = await fetch(`${s.url.replace(/\/$/, '')}/v1/health`);
      const ms = Math.round(performance.now() - t0);
      return { name: s.name, ok: res.ok, ms };
    } catch {
      return { name: s.name, ok: false, ms: 0 };
    }
  }));

  container.innerHTML = results.map(r => {
    const dot = r.ok ? 'bg-emerald-500' : 'bg-rose-500';
    const text = r.ok ? `${r.ms}ms` : 'OFFLINE';
    const pillStyle = r.ok ? 'bg-emerald-50/70 border-emerald-200 text-slate-700' : 'bg-rose-50 border-rose-200 text-rose-700';
    return `
      <span class="px-2.5 py-0.5 rounded-md border font-mono flex items-center gap-1.5 transition ${pillStyle}">
        <span class="w-1.5 h-1.5 rounded-full ${dot}"></span>
        <span class="font-semibold">${r.name}</span>
        <span class="text-slate-500">${text}</span>
      </span>
    `;
  }).join('');

  const isLocal = state.config.catalogUrl.includes('localhost');
  document.getElementById('envModePill').textContent = isLocal ? 'LOCAL (7071–7074)' : 'AZURE CLOUD';
}

// -------------------- Catalog & Cart --------------------
function renderProductSkeletons() {
  const grid = document.getElementById('productGrid');
  grid.innerHTML = Array.from({ length: 4 }).map(() => `
    <div class="glass-light rounded-2xl overflow-hidden p-4 space-y-4">
      <div class="h-44 rounded-xl skeleton-shimmer animate-shimmer"></div>
      <div class="h-3 w-1/3 rounded skeleton-shimmer animate-shimmer"></div>
      <div class="h-5 w-3/4 rounded skeleton-shimmer animate-shimmer"></div>
      <div class="h-8 w-full rounded-xl skeleton-shimmer animate-shimmer"></div>
    </div>
  `).join('');
}

async function loadProducts() {
  renderProductSkeletons();
  const q = document.getElementById('productSearch').value.trim();
  const params = new URLSearchParams();
  if (state.activeCategory !== 'All') params.set('category', state.activeCategory);
  if (q) params.set('q', q);

  try {
    const data = await apiCall(state.config.catalogUrl, `/v1/products?${params.toString()}`, { auth: false });
    state.products = data.items || [];
    renderProducts();
  } catch (err) {
    document.getElementById('productGrid').innerHTML =
      `<div class="col-span-full glass-light rounded-2xl p-8 text-center text-sm text-rose-600 font-medium">Could not reach catalog-service (${escapeHtml(err.message)}). Start local functions or check Endpoints.</div>`;
  }
}

function renderProducts() {
  const grid = document.getElementById('productGrid');
  if (!state.products.length) {
    grid.innerHTML = `
      <div class="col-span-full glass-light rounded-2xl p-10 text-center space-y-3 animate-fade-slide-up">
        <p class="text-slate-700 text-sm font-medium">No products found in Cosmos DB yet.</p>
        <p class="text-xs text-slate-500">Sign in with Google and click <strong>Seed Demo Catalog</strong> above.</p>
      </div>`;
    return;
  }

  grid.innerHTML = state.products.map((p, idx) => `
    <article style="animation-delay: ${idx * 65}ms" class="animate-fade-slide-up glass-light rounded-2xl overflow-hidden flex flex-col group hover:-translate-y-1.5 hover:shadow-xl hover:border-indigo-200 transition-all duration-300">
      <div class="relative h-48 overflow-hidden bg-slate-100">
        <img src="${escapeHtml(p.image_url)}" alt="${escapeHtml(p.name)}" class="w-full h-full object-cover group-hover:scale-105 transition-transform duration-500 ease-out" />
        <span class="absolute top-3 left-3 px-2.5 py-0.5 rounded-full bg-white/90 backdrop-blur-md text-[11px] font-semibold text-indigo-700 border border-slate-200/80 shadow-sm">
          ${escapeHtml(p.category)}
        </span>
        <span class="absolute bottom-3 right-3 px-2.5 py-0.5 rounded-md bg-white/90 backdrop-blur-md text-[11px] font-mono font-semibold border border-slate-200/80 shadow-sm ${p.stock_qty > 0 ? 'text-emerald-700' : 'text-rose-600'}">
          Stock: ${p.stock_qty}
        </span>
      </div>
      <div class="p-4 flex-1 flex flex-col justify-between space-y-4">
        <div>
          <div class="text-[11px] font-mono text-slate-400">${escapeHtml(p.sku)}</div>
          <h4 class="font-bold text-base text-slate-900 mt-0.5 group-hover:text-indigo-600 transition-colors">${escapeHtml(p.name)}</h4>
          <p class="text-xs text-slate-500 mt-1 line-clamp-2 leading-relaxed">${escapeHtml(p.description)}</p>
        </div>
        <div class="flex items-center justify-between pt-3 border-t border-slate-100">
          <span class="text-lg font-extrabold tabular-nums text-slate-900">${formatNGN(p.price_kobo)}</span>
          <button onclick="addToCart('${escapeHtml(p.id)}')" ${p.stock_qty <= 0 ? 'disabled' : ''} class="btn-press px-3.5 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-500 disabled:opacity-40 text-xs font-semibold text-white shadow-sm shadow-indigo-500/20 transition">
            Add to Cart
          </button>
        </div>
      </div>
    </article>
  `).join('');
}

window.addToCart = function (productId) {
  const prod = state.products.find(p => p.id === productId);
  if (!prod) return;
  const existing = state.cart.find(c => c.product_id === productId);
  if (existing) existing.quantity += 1;
  else state.cart.push({ product_id: prod.id, name: prod.name, price_kobo: prod.price_kobo, quantity: 1 });
  saveCart();

  // Animate cart badge pop
  const badge = document.getElementById('cartCount');
  badge.classList.add('scale-125');
  setTimeout(() => badge.classList.remove('scale-125'), 200);

  showToast(`Added ${prod.name} to cart`, 'success');
};

window.updateCartQty = function (productId, delta) {
  const item = state.cart.find(c => c.product_id === productId);
  if (!item) return;
  item.quantity += delta;
  if (item.quantity <= 0) state.cart = state.cart.filter(c => c.product_id !== productId);
  saveCart();
};

function saveCart() {
  localStorage.setItem('ec_cart', JSON.stringify(state.cart));
  renderCart();
}

function renderCart() {
  const count = state.cart.reduce((s, i) => s + i.quantity, 0);
  const total = state.cart.reduce((s, i) => s + i.price_kobo * i.quantity, 0);
  document.getElementById('cartCount').textContent = count;
  document.getElementById('cartTotal').textContent = formatNGN(total);

  const container = document.getElementById('cartItems');
  if (!state.cart.length) {
    container.innerHTML = '<div class="text-sm text-slate-400 text-center py-12">Your cart is empty.</div>';
    return;
  }
  container.innerHTML = state.cart.map(i => `
    <div class="p-3.5 rounded-xl bg-slate-50 border border-slate-200/80 flex items-center justify-between gap-3">
      <div>
        <div class="text-sm font-semibold text-slate-900">${escapeHtml(i.name)}</div>
        <div class="text-xs text-slate-500 tabular-nums">${formatNGN(i.price_kobo)} each</div>
      </div>
      <div class="flex items-center gap-2">
        <button onclick="updateCartQty('${escapeHtml(i.product_id)}', -1)" class="btn-press w-7 h-7 rounded-lg bg-white border border-slate-200 text-slate-700 hover:bg-slate-100 font-bold">-</button>
        <span class="text-xs font-mono font-semibold w-5 text-center text-slate-800">${i.quantity}</span>
        <button onclick="updateCartQty('${escapeHtml(i.product_id)}', 1)" class="btn-press w-7 h-7 rounded-lg bg-white border border-slate-200 text-slate-700 hover:bg-slate-100 font-bold">+</button>
      </div>
    </div>
  `).join('');
}

// -------------------- Checkout & Paystack --------------------
async function checkoutWithPaystack() {
  if (!state.idToken) return showToast('Please sign in with Google before checking out.', 'error');
  if (!state.cart.length) return showToast('Your cart is empty.', 'error');
  const shipping_address = document.getElementById('shippingAddress').value.trim();
  if (shipping_address.length < 5) return showToast('Enter a valid shipping address.', 'error');

  try {
    showToast('Step 1/2: Creating order in order-service...', 'info');
    const order = await apiCall(state.config.orderUrl, '/v1/orders', {
      method: 'POST',
      body: {
        items: state.cart.map(c => ({ product_id: c.product_id, quantity: c.quantity })),
        shipping_address,
      },
    });

    state.cart = [];
    saveCart();
    toggleCart(false);

    showToast(`Step 2/2: Initializing Paystack checkout for ${order.id}...`, 'info');
    await payForOrder(order.id);
  } catch (err) {
    showToast(`Checkout failed: ${err.message}`, 'error');
  }
}

window.payForOrder = async function (orderId) {
  try {
    const callbackUrl = window.location.origin + window.location.pathname;
    const payInit = await apiCall(state.config.paymentUrl, '/v1/payments/initialize', {
      method: 'POST',
      body: { order_id: orderId, callback_url: callbackUrl },
    });
    if (payInit.authorization_url) {
      showToast('Redirecting to Paystack Hosted Checkout...', 'success');
      window.location.href = payInit.authorization_url;
    }
  } catch (err) {
    showToast(`Paystack init error: ${err.message}`, 'error');
  }
};

async function handlePaystackReturnCallback() {
  const params = new URLSearchParams(window.location.search);
  const ref = params.get('reference') || params.get('trxref');
  if (!ref || !state.idToken) return;

  showToast(`Verifying Paystack payment ${ref}...`, 'info');
  try {
    const res = await apiCall(state.config.paymentUrl, `/v1/payments/verify/${encodeURIComponent(ref)}`);
    if (res.verified) {
      showToast(`Payment ${ref} verified! Order marked PAID & receipt queued.`, 'success');
    } else {
      showToast(`Paystack status: ${res.status}`, 'error');
    }
    window.history.replaceState({}, document.title, window.location.pathname);
    switchTab('orders');
    loadOrders();
  } catch (err) {
    showToast(`Verification failed: ${err.message}`, 'error');
  }
}

// -------------------- Orders --------------------
async function loadOrders() {
  if (!state.idToken) return showToast('Sign in with Google first.', 'error');
  const scopeAll = document.getElementById('chkAdminScope').checked;
  const path = scopeAll ? '/v1/orders?scope=all' : '/v1/orders';
  try {
    const data = await apiCall(state.config.orderUrl, path);
    const items = data.items || [];
    const list = document.getElementById('ordersList');
    if (!items.length) {
      list.innerHTML = '<div class="text-sm text-slate-500 text-center py-8">No orders found for your account yet.</div>';
      return;
    }
    list.innerHTML = items.map((o, idx) => {
      const badge = o.status === 'PAID'
        ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
        : 'bg-amber-50 text-amber-700 border-amber-200';
      return `
        <div style="animation-delay: ${idx * 50}ms" class="animate-fade-slide-up p-4 rounded-xl bg-slate-50/80 border border-slate-200 hover:border-indigo-200 flex flex-col sm:flex-row sm:items-center justify-between gap-4 transition">
          <div class="space-y-1">
            <div class="flex items-center gap-2">
              <span class="font-mono font-bold text-sm text-slate-900">${escapeHtml(o.id)}</span>
              <span class="px-2.5 py-0.5 rounded-full text-[11px] font-semibold border ${badge}">${escapeHtml(o.status)}</span>
            </div>
            <div class="text-xs text-slate-600">${o.items.length} item(s) • ${escapeHtml(o.shipping_address)}</div>
            <div class="text-[11px] font-mono text-slate-400">Created: ${escapeHtml(o.created_at)}</div>
          </div>
          <div class="flex items-center gap-3">
            <span class="text-base font-extrabold tabular-nums text-slate-900">${formatNGN(o.total_kobo)}</span>
            ${o.status !== 'PAID' ? `<button onclick="payForOrder('${escapeHtml(o.id)}')" class="btn-press px-3.5 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-xs font-semibold text-white shadow-sm transition">Pay Now</button>` : ''}
          </div>
        </div>
      `;
    }).join('');
  } catch (err) {
    showToast(`Failed to load orders: ${err.message}`, 'error');
  }
}

// -------------------- Notification Logs --------------------
async function loadNotificationLogs() {
  if (!state.idToken) return showToast('Sign in with Google first.', 'error');
  try {
    const data = await apiCall(state.config.notifUrl, '/v1/notifications/logs');
    const box = document.getElementById('notifLogsBox');
    box.innerHTML = (data.items || []).map(l => `
      <div class="p-2.5 rounded-lg bg-slate-50 border border-slate-200 flex items-center justify-between">
        <div class="truncate pr-2">
          <div class="font-semibold text-slate-800 truncate">${escapeHtml(l.subject)}</div>
          <div class="text-[11px] text-slate-500">From: ${escapeHtml(l.sender)} → ${escapeHtml(l.recipient)}</div>
        </div>
        <span class="px-2 py-0.5 rounded font-mono text-[10px] font-semibold ${l.status === 'SENT' ? 'bg-emerald-100 text-emerald-700' : 'bg-rose-100 text-rose-700'}">
          ${escapeHtml(l.status)}
        </span>
      </div>
    `).join('') || '<div class="text-slate-400">No email logs yet.</div>';
  } catch (err) {
    showToast(`Logs error: ${err.message}`, 'error');
  }
}

// -------------------- Animated Navigation & Modals --------------------
function switchTab(tabName) {
  ['storefront', 'orders', 'console'].forEach(t => {
    const el = document.getElementById(`tab-${t}`);
    if (t === tabName) {
      el.classList.remove('hidden', 'animate-fade-slide-up');
      void el.offsetWidth; // Reflow to re-trigger entrance animation
      el.classList.add('animate-fade-slide-up');
    } else {
      el.classList.add('hidden');
    }
  });
  document.querySelectorAll('.nav-tab').forEach(btn => {
    const active = btn.dataset.tab === tabName;
    if (btn.closest('nav')) {
      btn.className = `nav-tab px-4 py-1.5 rounded-lg text-sm font-semibold transition-all duration-200 ${
        active ? 'bg-white text-indigo-600 shadow-sm' : 'text-slate-600 hover:text-slate-900'
      }`;
    } else {
      btn.className = `nav-tab flex-1 py-1.5 rounded-lg text-xs font-semibold transition-all duration-200 ${
        active ? 'bg-indigo-600 text-white shadow-sm' : 'text-slate-600 bg-slate-100'
      }`;
    }
  });
}

function toggleCart(open) {
  const drawer = document.getElementById('cartDrawer');
  const panel = document.getElementById('cartPanel');
  if (open) {
    drawer.classList.remove('pointer-events-none', 'opacity-0');
    panel.classList.remove('translate-x-full');
  } else {
    drawer.classList.add('pointer-events-none', 'opacity-0');
    panel.classList.add('translate-x-full');
  }
}

function toggleSettings(open) {
  const modal = document.getElementById('settingsModal');
  const panel = document.getElementById('settingsPanel');
  if (open) {
    modal.classList.remove('pointer-events-none', 'opacity-0');
    panel.classList.remove('scale-95');
    panel.classList.add('scale-100');
  } else {
    modal.classList.add('pointer-events-none', 'opacity-0');
    panel.classList.remove('scale-100');
    panel.classList.add('scale-95');
  }
}

window.openSettings = function () {
  document.getElementById('cfgGoogleClientId').value = state.config.googleClientId;
  document.getElementById('cfgCatalogUrl').value = state.config.catalogUrl;
  document.getElementById('cfgOrderUrl').value = state.config.orderUrl;
  document.getElementById('cfgPaymentUrl').value = state.config.paymentUrl;
  document.getElementById('cfgNotifUrl').value = state.config.notifUrl;
  toggleSettings(true);
};

// -------------------- Wire Event Listeners --------------------
document.addEventListener('DOMContentLoaded', () => {
  lucide.createIcons();
  syncUserFromToken();
  renderCart();
  pingAllServices();
  loadProducts();
  handlePaystackReturnCallback();

  const gsiTimer = setInterval(() => {
    if (window.google?.accounts?.id) {
      clearInterval(gsiTimer);
      initGoogleAuth();
    }
  }, 250);

  document.querySelectorAll('.nav-tab').forEach(b =>
    b.addEventListener('click', () => switchTab(b.dataset.tab))
  );
  document.querySelectorAll('.cat-pill').forEach(b =>
    b.addEventListener('click', () => {
      state.activeCategory = b.dataset.cat;
      document.querySelectorAll('.cat-pill').forEach(p => {
        p.className = p === b
          ? 'cat-pill btn-press px-4 py-1.5 rounded-full text-xs font-semibold bg-indigo-600 text-white shadow-sm transition'
          : 'cat-pill btn-press px-4 py-1.5 rounded-full text-xs font-semibold bg-white border border-slate-200 text-slate-600 hover:text-slate-900 hover:border-slate-300 transition';
      });
      loadProducts();
    })
  );

  document.getElementById('productSearch').addEventListener('input', loadProducts);
  document.getElementById('btnPingAll').addEventListener('click', pingAllServices);
  document.getElementById('btnRefreshProducts').addEventListener('click', loadProducts);
  document.getElementById('btnLogout').addEventListener('click', logout);
  document.getElementById('btnVerifyPass').addEventListener('click', verifyDigitalPass);
  document.getElementById('btnLoadOrders').addEventListener('click', loadOrders);
  document.getElementById('btnLoadNotifLogs').addEventListener('click', loadNotificationLogs);
  document.getElementById('btnClearTraces').addEventListener('click', () => {
    state.traces = [];
    renderTraces();
  });

  document.getElementById('btnCopyToken').addEventListener('click', () => {
    if (!state.idToken) return showToast('Not signed in.', 'error');
    navigator.clipboard.writeText(state.idToken);
    showToast('Copied Google OIDC Bearer JWT!', 'success');
  });

  document.getElementById('btnSeedCatalog').addEventListener('click', async () => {
    if (!state.idToken) return showToast('Sign in with Google first to seed demo products.', 'error');
    try {
      await apiCall(state.config.catalogUrl, '/v1/products/seed', { method: 'POST' });
      showToast('Demo catalog seeded in Cosmos DB!', 'success');
      loadProducts();
    } catch (err) {
      showToast(err.message, 'error');
    }
  });

  document.getElementById('btnOpenCart').addEventListener('click', () => toggleCart(true));
  document.getElementById('btnCloseCart').addEventListener('click', () => toggleCart(false));
  document.getElementById('cartBackdrop').addEventListener('click', () => toggleCart(false));
  document.getElementById('btnCheckoutPaystack').addEventListener('click', checkoutWithPaystack);

  document.getElementById('btnOpenSettings').addEventListener('click', openSettings);
  document.getElementById('btnCloseSettings').addEventListener('click', () => toggleSettings(false));
  document.getElementById('settingsBackdrop').addEventListener('click', () => toggleSettings(false));

  document.getElementById('btnPresetLocal').addEventListener('click', () => {
    document.getElementById('cfgCatalogUrl').value = DEFAULT_CONFIG.catalogUrl;
    document.getElementById('cfgOrderUrl').value = DEFAULT_CONFIG.orderUrl;
    document.getElementById('cfgPaymentUrl').value = DEFAULT_CONFIG.paymentUrl;
    document.getElementById('cfgNotifUrl').value = DEFAULT_CONFIG.notifUrl;
  });
  document.getElementById('btnPresetAzure').addEventListener('click', () => {
    document.getElementById('cfgCatalogUrl').value = 'https://func-ec-catalog-ec0154909.azurewebsites.net/api';
    document.getElementById('cfgOrderUrl').value = 'https://func-ec-order-ec0154909.azurewebsites.net/api';
    document.getElementById('cfgPaymentUrl').value = 'https://func-ec-payment-ec0154909.azurewebsites.net/api';
    document.getElementById('cfgNotifUrl').value = 'https://func-ec-notif-ec0154909.azurewebsites.net/api';
  });

  document.getElementById('formSettings').addEventListener('submit', (e) => {
    e.preventDefault();
    state.config = {
      googleClientId: document.getElementById('cfgGoogleClientId').value.trim(),
      catalogUrl: document.getElementById('cfgCatalogUrl').value.trim(),
      orderUrl: document.getElementById('cfgOrderUrl').value.trim(),
      paymentUrl: document.getElementById('cfgPaymentUrl').value.trim(),
      notifUrl: document.getElementById('cfgNotifUrl').value.trim(),
    };
    localStorage.setItem('ec_config', JSON.stringify(state.config));
    toggleSettings(false);
    showToast('Configuration saved!', 'success');
    initGoogleAuth();
    pingAllServices();
    loadProducts();
  });

  // API Console Forms
  document.getElementById('createProdPriceKobo').addEventListener('input', (e) => {
    document.getElementById('createProdNgnHint').textContent = formatNGN(e.target.value || 0);
  });

  document.getElementById('createProdImageUrl').addEventListener('input', (e) => {
    const url = e.target.value.trim();
    const img = document.getElementById('createProdImgPreview');
    if (url.startsWith('http://') || url.startsWith('https://')) {
      img.src = url;
      img.classList.remove('hidden');
    } else {
      img.classList.add('hidden');
      img.removeAttribute('src');
    }
  });

  document.getElementById('formCreateProduct').addEventListener('submit', async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const imageUrl = (fd.get('image_url') || '').toString().trim();

    const payload = {
      sku: fd.get('sku'),
      name: fd.get('name'),
      category: fd.get('category'),
      description: fd.get('description'),
      price_kobo: Number(fd.get('price_kobo')),
      stock_qty: Number(fd.get('stock_qty')),
      ...(imageUrl ? { image_url: imageUrl } : {}),
    };

    try {
      await apiCall(state.config.catalogUrl, '/v1/products', {
        method: 'POST',
        body: payload,
      });
      showToast('Admin product created!', 'success');
      e.target.reset();
      document.getElementById('createProdNgnHint').textContent = '₦0.00';
      document.getElementById('createProdImgPreview').classList.add('hidden');
      loadProducts();
    } catch (err) {
      showToast(err.message, 'error');
    }
  });

  document.getElementById('formTestEmail').addEventListener('submit', async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    try {
      await apiCall(state.config.notifUrl, '/v1/notifications/test', {
        method: 'POST',
        body: {
          recipient_email: fd.get('recipient_email') || null,
          subject: fd.get('subject'),
        },
      });
      showToast('Test email sent via Microsoft Graph!', 'success');
      loadNotificationLogs();
    } catch (err) {
      showToast(err.message, 'error');
    }
  });

  document.getElementById('btnVerifyManualRef').addEventListener('click', async () => {
    const ref = document.getElementById('manualPayRef').value.trim();
    if (!ref) return;
    try {
      const res = await apiCall(state.config.paymentUrl, `/v1/payments/verify/${encodeURIComponent(ref)}`);
      showToast(res.verified ? 'Payment Verified!' : `Status: ${res.status}`, res.verified ? 'success' : 'info');
    } catch (err) {
      showToast(err.message, 'error');
    }
  });

  document.getElementById('btnTestForgedWebhook').addEventListener('click', async () => {
    try {
      await apiCall(state.config.paymentUrl, '/v1/payments/webhook', {
        method: 'POST',
        auth: false,
        extraHeaders: { 'x-paystack-signature': 'forged_invalid_hmac_signature_demo' },
        body: { event: 'charge.success', data: { reference: 'FAKE-REF', status: 'success' } },
      });
    } catch (err) {
      showToast(`Security Check Passed! Server rejected request: ${err.message}`, 'success');
    }
  });

  document.getElementById('btnLookupOrder').addEventListener('click', async () => {
    const id = document.getElementById('lookupOrderId').value.trim();
    if (!id) return;
    try {
      await apiCall(state.config.orderUrl, `/v1/orders/${encodeURIComponent(id)}`);
      showToast(`Order ${id} loaded in Telemetry Inspector.`, 'success');
    } catch (err) {
      showToast(err.message, 'error');
    }
  });
});