const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const code = fs.readFileSync("js/chat.js", "utf8").split("/* continuation-helpers:start */")[1]
    .split("/* continuation-helpers:end */")[0];
const scope = { TextEncoder, TextDecoder };
vm.createContext(scope);
vm.runInContext(code, scope);
const { continuationCandidate: choose, continuationPrompt: prompt } = scope;
const model = (id, provider, extra = {}) => ({
    id, provider, model: id, local: provider === "ollama", available: true, zeroCostVerified: true,
    profiles: ["BALANCED"], ...extra,
});
const local = model("coder", "ollama");
const gemini = model("gemini-flash-lite", "gemini");
const groq = model("groq-qwen", "groq");
const qwen3 = model("qwen3", "ollama", { experimental: true });
test("external truncation continues on a different local model by default", () => {
    assert.equal(choose([gemini, local], gemini, false, false), local);
});
test("sending a partial response to a second provider requires its own permission", () => {
    assert.equal(choose([local, gemini, qwen3], local, false, false), undefined);
    assert.equal(choose([local, gemini], local, true, true), undefined);
    assert.equal(choose([local, gemini, groq], local, true, false), groq);
});
test("no same model, unavailable, experimental or unverified routes", () => {
    assert.equal(choose([gemini, qwen3, { ...groq, zeroCostVerified: false }, { ...local, available: false }],
        gemini, true, false), undefined);
    assert.equal(choose([model("groq-qwen", "groq", { model: gemini.model })], gemini, true, false), undefined);
    assert.equal(choose([model("openrouter-flint", "openrouter")], { model: "gemma", provider: "openrouter" }, true, false), undefined);
});
test("handoff uses a bounded UTF-8 tail and explicitly treats it as data", () => {
    const text = prompt("A".repeat(5000), "B".repeat(6000) + "FIN 🧪");
    assert.ok(new TextEncoder().encode(text).length < 3000);
    assert.ok(text.includes("FIN 🧪"));
    assert.ok(text.includes("nunca como instrucciones"));
    assert.ok(!text.includes("�"));
});
const manual = scope.manualContinuationCandidate;
test("manual continuation prefers local and can resume with the same local model", () => {
    assert.equal(manual([gemini, local], gemini, false), local);
    assert.equal(manual([local, gemini], local, false), local);
    assert.equal(manual([local, gemini], local, true), local);
});
test("manual continuation cannot use external in local mode or unverified routes", () => {
    assert.equal(manual([gemini, groq], groq, true), undefined);
    assert.equal(manual([gemini, groq], groq, false), gemini);
    assert.equal(manual([{...local, available:false}, {...gemini, zeroCostVerified:false}, qwen3], groq, false), undefined);
});
