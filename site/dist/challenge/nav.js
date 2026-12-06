// Signed-in visitors see "Your account" instead of "Join the movement". lc_in mirrors the HttpOnly session cookie.
if (/(^|;\s*)lc_in=1/.test(document.cookie)) document.querySelectorAll('.join-btn').forEach(a => { a.textContent = 'Your account'; a.href = '/challenge/account'; });
document.querySelectorAll('.app-nav a').forEach(a => { if (location.pathname.startsWith(a.pathname)) a.setAttribute('aria-current', 'page'); });
