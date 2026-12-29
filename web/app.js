(() => {
  const api = window.fraudlensApi;
  const signIn = window.fraudlensSignIn;
  const $ = (id) => document.getElementById(id);

  // The same names the reasons use, from src/fraudlens/model/reasons.py. A test compares them.
  const CATEGORY_NAMES = {
    entertainment: "entertainment",
    food_dining: "food and dining",
    gas_transport: "gas and transport",
    grocery_net: "online groceries",
    grocery_pos: "store groceries",
    health_fitness: "health and fitness",
    home: "home goods",
    kids_pets: "kids and pets",
    misc_net: "miscellaneous online purchases",
    misc_pos: "miscellaneous store purchases",
    personal_care: "personal care",
    shopping_net: "online shopping",
    shopping_pos: "store shopping",
    travel: "travel",
  };

  const DECISIONS = {
    approve: { title: "Approve", past: "approved", why: "What kept the score down" },
    refer: { title: "Refer to an analyst", past: "referred", why: "Why it was referred" },
    decline: { title: "Decline", past: "declined", why: "Why it was declined" },
  };

  const MAX_CHAT_WAIT_MS = 90_000;
  let current = null; // the case on screen, or null
  let pulling = false;
  let asking = false;
  let call = null; // what the analyst said about a referred case: "fraud", "legitimate", or null
  let answeredIds = []; // questions Claude has answered about this case, oldest first

  // Everything goes in as text, never as HTML, so nothing in the data or an answer can run.
  function el(tag, text, className) {
    const node = document.createElement(tag);
    if (text != null) node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  const money = (n) => n.toLocaleString("en-US", { style: "currency", currency: "USD" });
  const wait = (ms) => new Promise((done) => setTimeout(done, ms));

  function when(text) {
    return new Date(text).toLocaleString("en-US", { dateStyle: "long", timeStyle: "short" });
  }

  function scoreText(score) {
    if (score < 0.001) return "under 0.001";
    if (score > 0.999) return "over 0.999";
    return score.toFixed(3);
  }

  function setMessage(text) {
    $("message").textContent = text ?? "";
    $("message").hidden = !text;
  }

  // Scoring

  async function pull(pick) {
    if (pulling) return;
    pulling = true;
    current = null;
    $("empty").hidden = true;
    $("details").hidden = true;
    clearChat();
    setPullBusy(true);
    setMessage("Scoring the transaction...");
    const slow = setTimeout(
      () => setMessage("Still scoring. The first one can take a minute while the model starts up."),
      5000,
    );
    try {
      const scored = await api.score(pick);
      showCase(scored);
      current = scored;
      openChat(scored);
      setMessage(null);
    } catch (error) {
      console.error(error);
      $("details").hidden = true;
      const signedOut = !$("signed-out").hidden;
      setMessage(signedOut ? null : "Couldn't score a transaction. Pull again to retry.");
    } finally {
      clearTimeout(slow);
      setPullBusy(false);
      pulling = false;
    }
  }

  function setPullBusy(busy) {
    $("pull").querySelector("button").disabled = busy;
  }

  function showCase({ transaction: t, result }) {
    const decision = DECISIONS[result.decision];

    $("amount").textContent = money(t.amount);
    $("merchant").textContent = `at ${t.merchant}`;
    $("when").textContent = when(t.transacted_at);

    $("verdict").className = `verdict ${result.decision}`;
    $("decision").textContent = decision.title;
    $("decision-note").textContent = decisionNote(result);
    showScale(result);

    $("reasons-title").textContent = decision.why;
    $("reasons-title").hidden = !result.reasons.length;
    // With the model down, the only reason is that it's down, and that doesn't come from the model.
    $("reasons-source").hidden = !result.reasons.length || result.score === null;
    // An approval can also come with what pushed the score up, which goes in its own list.
    const isRaised = (reason) => result.decision === "approve" && reason.push > 0;
    const raised = result.reasons.filter(isRaised);
    const main = result.reasons.filter((reason) => !isRaised(reason));
    $("reasons").replaceChildren(...main.map((reason) => el("li", reason.text)));
    $("raised").hidden = !raised.length;
    $("raised-reasons").replaceChildren(...raised.map((reason) => el("li", reason.text)));

    showFacts(t);
    // On a referred case, the analyst makes the call before seeing the label.
    call = null;
    const needsCall = result.decision === "refer";
    $("call").hidden = !needsCall;
    $("your-call").hidden = true;
    $("reveal").hidden = needsCall;
    $("reveal").disabled = false;
    $("answer").hidden = true;
    $("details").hidden = false;
  }

  function decisionNote({ decision, score }) {
    if (score == null) return "The model was unavailable, so there's no score for this one.";
    if (decision === "approve") return "The score is low enough to approve without an analyst.";
    if (decision === "decline") return "The score is high enough to decline without an analyst.";
    return "The score is in the middle, so a person should decide.";
  }

  function showScale({ score, cutoffs }) {
    $("scale").hidden = score == null;
    if (score == null) return;
    $("scale").style.setProperty("--refer-from", cutoffs.refer);
    $("scale").style.setProperty("--decline-from", cutoffs.decline);
    $("marker").style.left = `${score * 100}%`;
    // The model label shares a line with the score, on whichever side has room. Near the middle, the
    // score hangs off the marker on the side away from the label.
    const high = score >= 0.5;
    const nearMiddle = Math.abs(score - 0.5) < 0.15;
    const edge = score < 0.14 ? "left" : score > 0.86 ? "right" : "";
    $("marker").dataset.edge = nearMiddle ? (high ? "left" : "right") : edge;
    $("scale").classList.toggle("high", high);
    $("score").textContent = `Score ${scoreText(score)}`;
    $("cutoffs").textContent =
      `Refer starts at ${cutoffs.refer.toFixed(3)}, decline at ${cutoffs.decline.toFixed(3)}.`;
  }

  function showFacts(t) {
    const missing = t.is_online ? "Not recorded" : "None, bought in a store";
    const distance =
      t.distance_from_home_km == null
        ? "Unknown, online"
        : `${Math.round(t.distance_from_home_km).toLocaleString("en-US")} km`;
    const facts = [
      ["Customer", t.customer_name ?? "Not recorded"],
      ["Home city", `${t.home_city}, ${t.home_state}`],
      ["Customer ID", t.customer_id],
      ["Card", `ending in ${t.card_last4}`],
      ["Purchase type", CATEGORY_NAMES[t.category] ?? t.category],
      ["Distance from home", distance],
      ["IP address", t.ip_address ?? missing],
      ["Device", t.device_id ?? missing],
    ];
    $("facts").replaceChildren(
      ...facts.map(([name, value]) => {
        const row = el("div");
        row.append(el("dt", name), el("dd", value));
        return row;
      }),
    );
  }

  function makeCall(choice) {
    call = choice;
    $("call").hidden = true;
    $("your-call").textContent = `Your call: ${choice}.`;
    $("your-call").hidden = false;
    $("reveal").hidden = false;
    $("reveal").focus({ preventScroll: true });
  }

  async function reveal() {
    const shown = current;
    $("reveal").disabled = true;
    try {
      const { is_fraud: isFraud } = await api.reveal(shown.transaction.transaction_id);
      if (current !== shown) return;
      if (typeof isFraud !== "boolean") throw new Error("The response had no label");
      const label = el("strong", isFraud ? "It was fraud." : "It wasn't fraud.");
      $("answer").replaceChildren(label, ` ${outcome(shown.result.decision, isFraud)}`);
      $("reveal").hidden = true;
    } catch (error) {
      console.error(error);
      if (current !== shown) return;
      $("answer").textContent = "Couldn't get the label. Try again.";
      $("reveal").disabled = false;
    }
    $("answer").hidden = false;
  }

  function outcome(decision, isFraud) {
    if (decision === "refer") {
      return (call === "fraud") === isFraud ? "You made the right call." : "You called it wrong.";
    }
    if (decision === "decline") {
      return isFraud
        ? "FraudLens declined it, which was the right call."
        : "FraudLens turned away a good purchase.";
    }
    return isFraud
      ? "FraudLens approved it, so this one got through."
      : "FraudLens approved it, which was the right call.";
  }

  // Chat

  function clearChat() {
    asking = false;
    answeredIds = [];
    $("thread").replaceChildren();
    $("suggestions").replaceChildren();
    $("question").value = "";
    $("question").placeholder = "Pull a transaction first";
    setChatEnabled(false);
  }

  function setChatEnabled(enabled) {
    $("question").disabled = !enabled;
    $("send").disabled = !enabled;
    for (const button of $("suggestions").children) button.disabled = !enabled;
  }

  function openChat({ transaction, result }) {
    const questions = [
      `Why was this ${DECISIONS[result.decision].past}?`,
      "What other transactions look like this one?",
      ...(transaction.device_id ? ["Who else has used this device?"] : []),
      "Which home cities have the most fraud?",
      "Is fraud higher on rainy days?",
    ];
    $("suggestions").replaceChildren(
      ...questions.map((question) => {
        const button = el("button", question);
        button.type = "button";
        button.addEventListener("click", () => ask(question));
        return button;
      }),
    );
    $("question").placeholder = "Ask about this transaction";
    setChatEnabled(true);
  }

  async function ask(question) {
    const about = current;
    if (!about || asking || !question) return;
    asking = true;
    setChatEnabled(false);
    $("question").value = "";
    for (const button of $("suggestions").children) {
      if (button.textContent === question) button.remove();
    }
    const reply = el("div", "Looking it up...", "reply waiting");
    $("thread").append(el("p", question, "asked"), reply);
    scrollChat();
    try {
      const result = await waitForAnswer(about, question);
      if (current !== about) return;
      showReply(reply, result);
    } catch (error) {
      console.error(error);
      if (current !== about) return;
      reply.textContent = "Couldn't get an answer. Ask again to retry.";
      reply.className = "reply failed";
    }
    asking = false;
    setChatEnabled(true);
    $("question").focus({ preventScroll: true });
    scrollChat();
  }

  // An answer can take longer than one web request is allowed to, so the page checks back for it.
  async function waitForAnswer(about, question) {
    const { question_id: id } = await api.ask(
      about.transaction.transaction_id,
      question,
      answeredIds,
    );
    const giveUpAt = Date.now() + MAX_CHAT_WAIT_MS;
    while (current === about) {
      const result = await api.checkQuestion(id);
      if (result.status === "done") {
        if (current === about) answeredIds.push(id);
        return result;
      }
      if (result.status === "failed") throw new Error("The question failed");
      if (Date.now() > giveUpAt) throw new Error("The answer took too long");
      await wait(api.pollMs);
    }
    return null; // a new transaction was pulled, so nobody needs this answer
  }

  function showReply(reply, { answer, queries }) {
    reply.className = "reply";
    const lookups = el("div", null, "lookups");
    if (queries.length) {
      const list = el("ul");
      list.append(
        ...queries.map((q) =>
          el("li", `${q.name}: ${q.rows.toLocaleString("en-US")} ${q.rows === 1 ? "row" : "rows"}`),
        ),
      );
      lookups.append(el("p", "Lookups behind this answer"), list);
    } else {
      lookups.append(el("p", "No lookups ran for this answer"));
    }
    reply.replaceChildren(el("p", answer, "answer-text"), lookups);
    if (api.isSample) reply.prepend(el("p", "Sample answer, not from Claude", "sample-tag"));
  }

  function scrollChat() {
    $("thread").scrollTop = $("thread").scrollHeight;
  }

  // Sign-in. Sample mode doesn't need it.

  function showSignIn(note) {
    current = null;
    clearChat();
    $("question").placeholder = "Sign in first";
    setMessage(null);
    if (note) $("sign-in-note").textContent = note;
    for (const id of ["pull", "empty", "details", "sign-out"]) $(id).hidden = true;
    $("signed-out").hidden = false;
  }

  async function openPage() {
    if (api.isSample) return;
    for (const id of ["pull", "empty"]) $(id).hidden = true;
    try {
      await signIn.finish();
    } catch (error) {
      console.error(error);
      showSignIn("That sign-in didn't work. Try again.");
      return;
    }
    if (!signIn.token()) {
      showSignIn();
      return;
    }
    for (const id of ["pull", "empty", "sign-out"]) $(id).hidden = false;
    api.wake();
  }

  window.addEventListener("fraudlens-signed-out", () => {
    showSignIn("Your sign-in ran out. Sign in again to keep going.");
  });
  $("sign-in").addEventListener("click", () => signIn.start());
  $("sign-out").addEventListener("click", () => signIn.signOut());

  $("sample-note").hidden = !api.isSample;
  $("pull").addEventListener("submit", (event) => {
    event.preventDefault();
    pull(new FormData(event.target).get("pick"));
  });
  for (const button of $("call").querySelectorAll("button")) {
    button.addEventListener("click", () => makeCall(button.value));
  }
  $("reveal").addEventListener("click", reveal);
  $("ask").addEventListener("submit", (event) => {
    event.preventDefault();
    ask($("question").value.trim());
  });
  openPage();
})();
