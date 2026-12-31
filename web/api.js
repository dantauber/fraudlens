// Everything the page asks the backend for. app.js only knows these five functions, so if a
// response changes, this is the file to change.
//
//   score(pick)                           -> { transaction, result }
//   ask(transactionId, text, previousIds) -> { question_id }
//   checkQuestion(id)                     -> { status: "running" | "done" | "failed",
//                                              answer, queries }
//   reveal(transactionId)                 -> { is_fraud }
//   wake()                                -> nothing. It starts everything up ahead of time
//
// The routes are in infra/web.yaml. The true label only ever comes from reveal(), so the page can't
// show or leak it early.
(() => {
  const { apiUrl } = window.FRAUDLENS_CONFIG;
  const signIn = window.fraudlensSignIn;
  const wait = (ms) => new Promise((done) => setTimeout(done, ms));

  async function request(method, path, body) {
    const headers = { Authorization: `Bearer ${signIn.token()}` };
    if (body) headers["Content-Type"] = "application/json";
    const response = await fetch(apiUrl + path, {
      method,
      headers,
      body: body && JSON.stringify(body),
    });
    if (response.status === 401) {
      signIn.forget();
      window.dispatchEvent(new Event("fraudlens-signed-out"));
    }
    if (!response.ok) {
      const error = new Error(`${method} ${path} returned ${response.status}`);
      throw Object.assign(error, { status: response.status });
    }
    const data = await response.json();
    if (data.error) {
      const error = new Error(`${method} ${path}: ${data.error}`);
      // The day's question limit is the one error the analyst should read in full.
      throw Object.assign(error, { limitMessage: data.limit_reached && data.error });
    }
    return data;
  }

  // API Gateway gives up after 30 seconds, but the model can take longer than that to wake up. It
  // keeps waking up in the meantime, so trying again works.
  const choose = (pick) => request("GET", `/demo-picks/${pick}`);

  let modelAwake = null; // done when the model is up, or when waking it didn't work

  async function requestScore(body) {
    // A request sent while the model is waking up can start a second copy and wait even longer.
    await modelAwake;
    for (let triesLeft = 2; ; triesLeft -= 1) {
      try {
        return await request("POST", "/score", body);
      } catch (error) {
        if (![503, 504].includes(error.status) || !triesLeft) throw error;
      }
      await wait(3000);
    }
  }

  const live = {
    isSample: false,
    pollMs: 500,
    // AWS shuts these down when nobody's using them, and the model can take 20 seconds to start. If
    // this fails, nothing is lost. The first real request just takes longer.
    wake() {
      const ignore = (error) => console.warn("Couldn't wake it up early", error);
      modelAwake = request("POST", "/score", { wake: true }).catch(ignore);
      request("POST", "/questions", { wake: true }).catch(ignore);
      choose("fraud").catch(ignore);
    },
    // The scoring function can't see which cases are fraud or tricky, and it shouldn't. So for those
    // picks, the function that holds the answers chooses a transaction, and scoring only gets its ID.
    async score(pick) {
      if (pick === "random") return requestScore({ pick });
      const { transaction_id } = await choose(pick);
      return requestScore({ transaction_id });
    },
    ask: (transactionId, question, previousIds) =>
      request("POST", "/questions", {
        transaction_id: transactionId,
        question,
        previous_ids: previousIds,
      }),
    checkQuestion: (id) => request("GET", `/questions/${encodeURIComponent(id)}`),
    reveal: (transactionId) =>
      request("GET", `/transactions/${encodeURIComponent(transactionId)}/answer`),
  };

  // Sample mode. The files load as scripts, not with fetch, so the page also works when it's
  // opened straight from disk. The answers file isn't loaded until the first reveal.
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
    wake() {},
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
