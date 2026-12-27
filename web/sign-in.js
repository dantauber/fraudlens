// Sign-in through Cognito's own page, so a password never touches this one.
//
// Cognito sends the browser back here with a one-time code, and the page trades the code for a token
// that goes with every API request. PKCE ties the code to the browser that asked for it. The token
// is kept until the tab closes or it expires.
(() => {
  const { signInUrl, clientId } = window.FRAUDLENS_CONFIG;
  const PENDING = "fraudlens-pending-sign-in";
  const SESSION = "fraudlens-session";
  const home = `${location.origin}/`;

  const read = (key) => JSON.parse(sessionStorage.getItem(key));
  const write = (key, value) => sessionStorage.setItem(key, JSON.stringify(value));

  function base64Url(bytes) {
    return btoa(String.fromCharCode(...bytes))
      .replaceAll("+", "-")
      .replaceAll("/", "_")
      .replaceAll("=", "");
  }

  const randomText = () => base64Url(crypto.getRandomValues(new Uint8Array(32)));

  async function start() {
    const pending = { state: randomText(), verifier: randomText() };
    write(PENDING, pending);
    const hash = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(pending.verifier));
    const request = new URLSearchParams({
      response_type: "code",
      client_id: clientId,
      redirect_uri: home,
      scope: "openid",
      state: pending.state,
      code_challenge_method: "S256",
      code_challenge: base64Url(new Uint8Array(hash)),
    });
    location.assign(`${signInUrl}/oauth2/authorize?${request}`);
  }

  // Runs when the page loads. If Cognito just sent the browser back, this finishes the sign-in.
  async function finish() {
    const sent = new URLSearchParams(location.search);
    if (!sent.has("code") && !sent.has("error")) return;
    const pending = read(PENDING);
    sessionStorage.removeItem(PENDING);
    history.replaceState(null, "", location.pathname);
    if (sent.has("error")) throw new Error(`Sign-in failed: ${sent.get("error")}`);
    if (!pending || sent.get("state") !== pending.state) {
      throw new Error("This sign-in didn't start in this tab");
    }
    const response = await fetch(`${signInUrl}/oauth2/token`, {
      method: "POST",
      body: new URLSearchParams({
        grant_type: "authorization_code",
        client_id: clientId,
        redirect_uri: home,
        code: sent.get("code"),
        code_verifier: pending.verifier,
      }),
    });
    if (!response.ok) throw new Error(`The sign-in service returned ${response.status}`);
    const { access_token: token, expires_in: seconds } = await response.json();
    write(SESSION, { token, expiresAt: Date.now() + seconds * 1000 });
  }

  function token() {
    const session = read(SESSION);
    return session && Date.now() < session.expiresAt ? session.token : null;
  }

  const forget = () => sessionStorage.removeItem(SESSION);

  function signOut() {
    forget();
    const request = new URLSearchParams({ client_id: clientId, logout_uri: home });
    location.assign(`${signInUrl}/logout?${request}`);
  }

  window.fraudlensSignIn = { start, finish, token, forget, signOut };
})();
