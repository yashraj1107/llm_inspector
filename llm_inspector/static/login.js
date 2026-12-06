'use strict';

document.addEventListener('DOMContentLoaded', () => {
  const form = document.getElementById('login-form');
  const input = document.getElementById('token-input');
  const errEl = document.getElementById('login-error');
  if (!form || !input) return;

  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (errEl) errEl.textContent = '';
    const token = input.value.trim();
    if (!token) {
      if (errEl) errEl.textContent = 'Please enter a token.';
      return;
    }
    try {
      const res = await fetch('/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ token }),
      });
      if (res.ok) {
        window.location.href = '/';
      } else {
        if (errEl) errEl.textContent = 'Invalid authentication token.';
      }
    } catch (_) {
      if (errEl) errEl.textContent = 'Network error while signing in.';
    }
  });
});
