// Signed-in visitors see "Dashboard" instead of "Join the movement". lc_in mirrors the HttpOnly session cookie.
// Sessions from before cookies were site-wide (lc_in=1) are moved to Path=/ so /science sees them too.
if (/(^|;\s*)lc_in=1/.test(document.cookie)) new Image().src = '/challenge/api/session/move';
if (/(^|;\s*)lc_in=[12]/.test(document.cookie)) document.querySelectorAll('.join-btn').forEach(a => { a.textContent = 'Dashboard'; a.href = '/challenge/account'; });
document.querySelectorAll('.app-nav a').forEach(a => { if (location.pathname.startsWith(a.pathname)) a.setAttribute('aria-current', 'page'); });
