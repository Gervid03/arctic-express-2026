import type { Conditions } from "../db/schema";

/**
 * Contract with Part 1 (the shopping agent that talks to Keenable).
 * Part 1 implements POST {AGENT_URL}/chat with AgentChatInput → AgentChatOutput.
 * Until then, StubAgent returns canned candidates so the API, UI and MCP can be built.
 */

export interface CandidateInput {
  url: string;
  site?: string;
  title: string;
  brand?: string;
  image_url?: string;
  price_cents?: number;
  currency?: string;
  /** Category-specific attributes, e.g. { color: "navy", fill: "down", length: "long" } */
  attributes?: Record<string, unknown>;
  /** 0..1 */
  score?: number;
  /** One line: why this candidate fits (or doesn't). */
  reason?: string;
  /** Condition keys this candidate satisfies / violates. */
  matched?: string[];
  violated?: string[];
  /** Where the price was read (Keenable SELECT source). */
  source_url?: string;
  captured_at?: string;
}

/** A structured clarifying question, so a calling agent can answer it without a human. */
export interface AgentQuestion {
  id: string;
  text: string;
  type: "single_choice" | "multi_choice" | "number" | "text";
  options?: string[];
  /** Which condition bucket the answer goes into. */
  affects: "hard" | "soft";
}

export interface AgentChatInput {
  project: { id: string; title: string; request: string | null; category: string | null };
  message: string;
  /** Answers to previously asked questions, keyed by question id. */
  answers?: Record<string, unknown>;
  conditions: Conditions;
  history: { role: "user" | "assistant"; content: string }[];
  existing_candidates: { url: string; title: string; price_cents: number | null; status: string }[];
  entitlements: { max_candidates: number; search_budget: number };
}

export interface AgentChatOutput {
  reply: string;
  questions?: AgentQuestion[];
  conditions: Conditions;
  category?: string;
  candidates: CandidateInput[];
  usage?: { keenable_calls: number };
}

export interface ShoppingAgent {
  chat(input: AgentChatInput): Promise<AgentChatOutput>;
}

export class HttpAgent implements ShoppingAgent {
  constructor(private baseUrl: string) {}
  async chat(input: AgentChatInput): Promise<AgentChatOutput> {
    const res = await fetch(`${this.baseUrl.replace(/\/$/, "")}/chat`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(input),
    });
    if (!res.ok) throw new Error(`agent responded ${res.status}: ${await res.text()}`);
    return (await res.json()) as AgentChatOutput;
  }
}

// ---------------------------------------------------------------------------
// Stub agent: deterministic, offline. Understands a budget ("under €150"),
// warmth and a color preference for jackets; has a small laptop catalog too.
// ---------------------------------------------------------------------------

type Item = Required<Pick<CandidateInput, "url" | "site" | "title" | "brand" | "price_cents" | "currency">> & {
  attributes: Record<string, unknown>;
};

const JACKETS: Item[] = [
  ["northpeak.example", "NorthPeak Arctic Down Parka", "NorthPeak", 18900, { warmth: "arctic", color: "black", length: "long", waterproof: true }],
  ["northpeak.example", "NorthPeak Ridge Puffer", "NorthPeak", 12900, { warmth: "medium", color: "navy", length: "hip", waterproof: false }],
  ["fjellwear.example", "Fjell Insulated Parka", "Fjell", 14500, { warmth: "arctic", color: "blue", length: "long", waterproof: true }],
  ["fjellwear.example", "Fjell Light Shell", "Fjell", 7900, { warmth: "light", color: "red", length: "hip", waterproof: true }],
  ["urbanlayer.example", "UrbanLayer Wool Coat", "UrbanLayer", 11900, { warmth: "medium", color: "grey", length: "knee", waterproof: false }],
  ["urbanlayer.example", "UrbanLayer Quilted Jacket", "UrbanLayer", 6900, { warmth: "light", color: "blue", length: "hip", waterproof: false }],
  ["polarmarket.example", "Polar Expedition Jacket", "Polar", 24900, { warmth: "arctic", color: "orange", length: "hip", waterproof: true }],
  ["polarmarket.example", "Polar Everyday Parka", "Polar", 13900, { warmth: "arctic", color: "navy", length: "long", waterproof: true }],
  ["outletnord.example", "Nord Recycled Down Jacket", "Nord", 9900, { warmth: "medium", color: "blue", length: "hip", waterproof: false }],
  ["outletnord.example", "Nord Rain Parka", "Nord", 8900, { warmth: "light", color: "green", length: "long", waterproof: true }],
  ["skandimode.example", "Skandi Faux-Fur Hood Parka", "Skandi", 15900, { warmth: "arctic", color: "beige", length: "long", waterproof: true }],
  ["skandimode.example", "Skandi Kids Snow Jacket", "Skandi", 5900, { warmth: "arctic", color: "pink", length: "hip", waterproof: true, kids: true }],
].map(([site, title, brand, price, attributes]) => ({
  site: site as string,
  title: title as string,
  brand: brand as string,
  price_cents: price as number,
  currency: "EUR",
  url: `https://${site}/p/${(title as string).toLowerCase().replace(/[^a-z0-9]+/g, "-")}`,
  attributes: attributes as Record<string, unknown>,
}));

const LAPTOPS: Item[] = [
  ["techhub.example", "Aero 14 (16GB, 512GB)", "Aero", 99900, { ram_gb: 16, weight_kg: 1.3 }],
  ["techhub.example", "Aero 14 Pro (32GB, 1TB)", "Aero", 149900, { ram_gb: 32, weight_kg: 1.4 }],
  ["bytestore.example", "Nimbus 13 Air", "Nimbus", 89900, { ram_gb: 16, weight_kg: 1.1 }],
  ["bytestore.example", "Forge 16 Workstation", "Forge", 189900, { ram_gb: 64, weight_kg: 2.3 }],
  ["refurbly.example", "Nimbus 13 Air (refurbished)", "Nimbus", 64900, { ram_gb: 16, weight_kg: 1.1, refurbished: true }],
].map(([site, title, brand, price, attributes]) => ({
  site: site as string,
  title: title as string,
  brand: brand as string,
  price_cents: price as number,
  currency: "EUR",
  url: `https://${site}/p/${(title as string).toLowerCase().replace(/[^a-z0-9]+/g, "-")}`,
  attributes: attributes as Record<string, unknown>,
}));

const COLORS = ["black", "navy", "blue", "red", "grey", "orange", "green", "beige", "pink"];

export class StubAgent implements ShoppingAgent {
  async chat(input: AgentChatInput): Promise<AgentChatOutput> {
    const text = [input.project.title, input.project.request ?? "", ...input.history.map((h) => h.content), input.message]
      .join(" ")
      .toLowerCase();
    const hard = { ...input.conditions.hard };
    const soft = { ...input.conditions.soft };
    const answers = input.answers ?? {};

    const category = input.project.category ?? (/(laptop|notebook|macbook)/.test(text) ? "laptop" : "jacket");

    const budget = text.match(/(?:under|below|max|<|budget)\s*[€$]?\s*(\d{2,5})/) ?? text.match(/[€$]\s*(\d{2,5})/);
    if (budget) hard.max_price_cents = Number(budget[1]) * 100;
    if (typeof answers.budget === "number") hard.max_price_cents = answers.budget * 100;

    if (category === "jacket") {
      const warmth = (answers.warmth as string) ?? (/(arctic|very warm|winter)/.test(text) ? "arctic" : /(light|spring)/.test(text) ? "light" : undefined);
      if (warmth) hard.warmth = warmth;
      const color = (answers.color as string) ?? COLORS.find((c) => text.includes(c));
      if (color) soft.color = color;
      if (/(waterproof|rain)/.test(text)) soft.waterproof = true;
      if (!/(kid|child)/.test(text)) hard.adult = true;
    }

    const catalog = category === "laptop" ? LAPTOPS : JACKETS;
    const scored = catalog
      .map((item) => this.score(item, hard, soft))
      .filter((c) => c.violated!.length === 0)
      .sort((a, b) => b.score! - a.score!)
      .slice(0, input.entitlements.max_candidates);

    const questions: AgentChatOutput["questions"] = [];
    if (hard.max_price_cents === undefined)
      questions.push({ id: "budget", text: "What is your maximum budget in EUR?", type: "number", affects: "hard" });
    if (category === "jacket" && hard.warmth === undefined)
      questions.push({
        id: "warmth",
        text: "How warm does it need to be?",
        type: "single_choice",
        options: ["light", "medium", "arctic"],
        affects: "hard",
      });

    const top = scored[0];
    const reply =
      scored.length === 0
        ? "Nothing matches all your must-haves yet. Try relaxing the budget or warmth."
        : `Found ${scored.length} ${category}${scored.length > 1 ? "s" : ""} that fit. Best match: ${top.title} at €${(top.price_cents! / 100).toFixed(0)} — ${top.reason}` +
          (questions.length ? " A couple of questions will narrow it down." : "");

    return { reply, questions, conditions: { hard, soft }, category, candidates: scored, usage: { keenable_calls: 0 } };
  }

  private score(item: Item, hard: Record<string, unknown>, soft: Record<string, unknown>): CandidateInput {
    const matched: string[] = [];
    const violated: string[] = [];
    const a = item.attributes;
    if (typeof hard.max_price_cents === "number")
      (item.price_cents <= hard.max_price_cents ? matched : violated).push("max_price_cents");
    if (hard.warmth) (a.warmth === hard.warmth ? matched : violated).push("warmth");
    if (hard.adult) (a.kids ? violated : matched).push("adult");
    let score = 0.5;
    const notes: string[] = [];
    if (soft.color) {
      if (a.color === soft.color) {
        score += 0.25;
        matched.push("color");
        notes.push(`${a.color} as you wanted`);
      } else notes.push(`${a.color}, not ${soft.color}`);
    }
    if (soft.waterproof) {
      if (a.waterproof) {
        score += 0.1;
        matched.push("waterproof");
      } else notes.push("not waterproof");
    }
    if (typeof hard.max_price_cents === "number") {
      const headroom = (hard.max_price_cents - item.price_cents) / hard.max_price_cents;
      score += Math.max(0, headroom) * 0.3;
      if (headroom > 0.2) notes.push(`€${((hard.max_price_cents - item.price_cents) / 100).toFixed(0)} under budget`);
    }
    return {
      ...item,
      score: Math.min(1, Number(score.toFixed(3))),
      reason: notes.join(", ") || "fits your must-haves",
      matched,
      violated,
      source_url: item.url,
      captured_at: new Date().toISOString(),
    };
  }
}
