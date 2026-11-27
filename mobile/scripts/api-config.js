function validateApiUrl(value, access) {
  let url;
  try { url = new URL(value); } catch { throw new Error('EXPO_PUBLIC_API_URL must be an absolute backend URL.'); }
  if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password || url.search || url.hash || !/^\/$/.test(url.pathname)) {
    throw new Error('EXPO_PUBLIC_API_URL must be a backend origin (no credentials, path, query, or fragment).');
  }
  if (/your-domain|example\.(com|org|net)|<|>/.test(url.hostname)) {
    throw new Error('Replace the placeholder EXPO_PUBLIC_API_URL with your backend address.');
  }
  const privateHost = /^(localhost|127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|\[.*\]|0\.)/.test(url.hostname) || !url.hostname.includes('.') || url.hostname.endsWith('.local');
  if (access === 'public' && (url.protocol !== 'https:' || privateHost)) {
    throw new Error('Public APKs require a public HTTPS backend. Use the local-apk profile for LAN testing.');
  }
  return url.origin;
}

module.exports = { validateApiUrl };
