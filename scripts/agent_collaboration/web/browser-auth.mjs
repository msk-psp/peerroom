// Keep the signing key inside this origin's browser profile. A server restart
// invalidates the in-memory session, but never requires exporting this key.
async function profile(value) {
  const db = await new Promise((resolve, reject) => {
    const open = indexedDB.open('peer-browser', 1);
    open.onupgradeneeded = () => open.result.createObjectStore('registration');
    open.onerror = () => reject(open.error);
    open.onsuccess = () => resolve(open.result);
  });
  try {
    return await new Promise((resolve, reject) => {
      const tx = db.transaction('registration', value ? 'readwrite' : 'readonly');
      const store = tx.objectStore('registration');
      const request = value ? store.put(value, 'profile') : store.get('profile');
      tx.oncomplete = () => resolve(request.result);
      tx.onabort = () => reject(tx.error);
    });
  } finally {
    db.close();
  }
}

async function exchange(action, data) {
  const response = await fetch('/browser/' + action, {
    method: 'POST',
    mode: 'same-origin',
    redirect: 'error',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
    signal: AbortSignal.timeout(6500),
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error);
  return result;
}

function encode(bytes) {
  return btoa(String.fromCharCode(...new Uint8Array(bytes)));
}

export async function requestRegistration() {
  const keys = await crypto.subtle.generateKey(
    { name: 'RSA-PSS', modulusLength: 2048, publicExponent: new Uint8Array([1, 0, 1]), hash: 'SHA-256' },
    false,
    ['sign', 'verify']
  );
  const publicKey = await crypto.subtle.exportKey('spki', keys.publicKey);
  const { id } = await exchange('request', { public: encode(publicKey) });
  if (!/^[0-9a-f]{16}$/.test(id)) throw new Error('invalid_registration');
  await profile({ id, key: keys.privateKey });
  return id;
}

export async function resumeBrowser() {
  const stored = await profile();
  if (!stored) return null;
  const { id, key } = stored;
  const { challenge } = await exchange('challenge', { id });
  if (!/^[A-Za-z0-9_-]{43}$/.test(challenge)) throw new Error('invalid_challenge');
  const message = new TextEncoder().encode(
    `Peer browser v1\n${location.origin}\n${id}\n${challenge}`
  );
  const proof = await crypto.subtle.sign({ name: 'RSA-PSS', saltLength: 32 }, key, message);
  const { session } = await exchange('verify', { challenge, signature: encode(proof) });
  return session;
}
