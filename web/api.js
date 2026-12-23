// Everything the page asks the backend for. app.js only knows these four functions, so if a
// response changes, this is the file to change.
//
//   score(pick)              -> { transaction, result }
//   ask(transactionId, text) -> { question_id }
//   checkQuestion(id)        -> { status: "running" | "done" | "failed", answer, queries }
//   reveal(transactionId)    -> { is_fraud }
//
// Only /score is settled, with the scoring Lambda. The other routes are proposals until the chat and
// API Gateway steps are built. The true label only ever comes from reveal(), so the page can't show
// or leak it early.
//
// Sign-in isn't here yet. When Cognito is set up, its token gets added in request().
(() => {
  const { apiUrl } = window.FRAUDLENS_CONFIG;

  async function request(method, path, body) {
    const response = await fetch(apiUrl.replace(/\/$/, "") + path, {
      method,
      headers: body ? { "Content-Type": "application/json" } : {},
      body: body && JSON.stringify(body),
    });
    if (!response.ok) throw new Error(`${method} ${path} returned ${response.status}`);
    const data = await response.json();
    if (data.error) throw new Error(`${method} ${path}: ${data.error}`);
    return data;
  }

  const live = {
    isSample: false,
    pollMs: 1500,
    // The scoring function can't see which cases are fraud or tricky, and it shouldn't. So for those
    // picks, the function that holds the answers chooses a transaction, and scoring only gets its ID.
    async score(pick) {
      if (pick === "random") return request("POST", "/score", { pick });
      const { transaction_id } = await request("GET", `/demo-picks/${pick}`);
      return request("POST", "/score", { transaction_id });
    },
    ask: (transactionId, question) =>
      request("POST", "/questions", { transaction_id: transactionId, question }),
    checkQuestion: (id) => request("GET", `/questions/${encodeURIComponent(id)}`),
    reveal: (transactionId) =>
      request("GET", `/transactions/${encodeURIComponent(transactionId)}/answer`),
  };

  // Sample mode. The files load as scripts, not with fetch, so the page also works when it's
  // opened straight from disk. The answers file isn't loaded until the first reveal.
  const wait = (ms) => new Promise((done) => setTimeout(done, ms));
  const loading = {};

  function load(file) {
    loading[file] ??= new Promise((done, fail) => {
      const script = document.createElement("script");
      script.src = file;
      script.onload = done;
      script.onerror = () => fail(new Error(`Couldn't load ${file}`));
      document.head.append(script);
    });
    return loading[file];
  }

  const upNext = {}; // the cases left to show for each pick, so none repeats until all have shown
  const questions = new Map();

  function nextCase(pick) {
    const { cases, picks } = window.FRAUDLENS_SAMPLES;
    if (!upNext[pick]?.length) {
      const ids = pick === "random" ? cases.map((c) => c.transaction.transaction_id) : picks[pick];
      upNext[pick] = ids
        .map((id) => [Math.random(), id])
        .sort((a, b) => a[0] - b[0])
        .map(([, id]) => id);
    }
    const id = upNext[pick].pop();
    return cases.find((c) => c.transaction.transaction_id === id);
  }

  const sample = {
    isSample: true,
    pollMs: 500,
    async score(pick) {
      await Promise.all([load("sample-data.js"), wait(600)]);
      const { transaction, result } = nextCase(pick);
      return { transaction, result };
    },
    async ask(transactionId, question) {
      const { cases, general, fallback } = window.FRAUDLENS_SAMPLES;
      const current = cases.find((c) => c.transaction.transaction_id === transactionId);
      const reply = { ...general, ...current.answers }[question] ?? fallback;
      const id = String(questions.size + 1);
      questions.set(id, { checksLeft: 2, reply });
      return { question_id: id };
    },
    async checkQuestion(id) {
      const question = questions.get(id);
      if (question.checksLeft-- > 0) return { status: "running" };
      return { status: "done", ...question.reply };
    },
    async reveal(transactionId) {
      await load("sample-answers.js");
      return { is_fraud: window.FRAUDLENS_SAMPLE_ANSWERS[transactionId] };
    },
  };

  window.fraudlensApi = apiUrl ? live : sample;
})();
