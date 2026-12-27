(() => {
  const studio = document.getElementById("prompt-studio");
  if (!studio) return;

  const prompt = document.getElementById("ai-prompt");
  const model = document.getElementById("ai-model");
  const quoteText = document.getElementById("prompt-quote");
  const generate = document.getElementById("prompt-generate");
  const output = document.getElementById("prompt-output");
  const csrf = studio.querySelector("[name=csrfmiddlewaretoken]").value;
  let timer = null;
  let quote = null;
  let sequence = 0;

  async function post(url, values) {
    const body = new URLSearchParams({ ...values, csrfmiddlewaretoken: csrf });
    const response = await fetch(url, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8" },
      body,
    });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || "Request failed.");
    return payload;
  }

  async function refreshQuote() {
    const thisSequence = ++sequence;
    quote = null;
    generate.disabled = true;
    output.hidden = true;
    if (!prompt.value.trim()) {
      quoteText.textContent = "Enter a prompt to get a live quote.";
      return;
    }
    quoteText.textContent = "Calculating token count and cost…";
    try {
      const result = await post(studio.dataset.quoteUrl, { model: model.value, prompt: prompt.value });
      if (thisSequence !== sequence) return;
      quote = result;
      const mn2 = result.cost_mn2 ? ` (about ${result.cost_mn2} MN2)` : "";
      quoteText.textContent = `${result.total_tokens} estimated tokens (${result.tokenizer}); maximum ${result.cost_points} points${mn2}. Quote expires in 5 minutes.`;
      generate.disabled = false;
    } catch (error) {
      if (thisSequence !== sequence) return;
      quoteText.textContent = error.message;
    }
  }

  prompt.addEventListener("input", () => {
    window.clearTimeout(timer);
    timer = window.setTimeout(refreshQuote, 450);
  });
  model.addEventListener("change", refreshQuote);
  document.getElementById("prompt-optimize").addEventListener("click", () => {
    prompt.value = prompt.value.replace(/[ \t]+/g, " ").replace(/\n{3,}/g, "\n\n").trim();
    refreshQuote();
  });
  generate.addEventListener("click", async () => {
    if (!quote || generate.disabled) return;
    generate.disabled = true;
    quoteText.textContent = "Generating…";
    try {
      const result = await post(studio.dataset.generateUrl, {
        quote_id: quote.quote_id,
        prompt: prompt.value,
      });
      output.textContent = result.output;
      output.hidden = false;
      quoteText.textContent = `Complete: ${result.output_tokens} output tokens; charged ${result.cost_points} points.`;
      quote = null;
    } catch (error) {
      quoteText.textContent = error.message;
      generate.disabled = false;
    }
  });
})();
