import { createApp } from "../src/app";
import { Catalog } from "../src/billing/catalog";
import { FakeCreemGateway } from "../src/billing/creem";
import { processCreemEvent, type CreemEvent } from "../src/billing/webhooks";
import { loadConfig } from "../src/config";
import { StubTracker } from "../src/integrations/tracker";

export async function setup() {
  const config = loadConfig({ PGLITE_DIR: "memory://", CREEM_MODE: "fake", PUBLIC_URL: "http://test.local", SCHEDULER: "off" } as NodeJS.ProcessEnv);
  const tracker = new StubTracker();
  const instance = await createApp(config, { tracker, catalog: new Catalog({}) });
  const fake = instance.ctx.creem as FakeCreemGateway;

  async function api(method: string, path: string, opts: { key?: string; body?: unknown; headers?: Record<string, string> } = {}) {
    const res = await instance.app.request(path, {
      method,
      headers: { "content-type": "application/json", ...(opts.key && { authorization: `Bearer ${opts.key}` }), ...opts.headers },
      body: opts.body === undefined ? undefined : JSON.stringify(opts.body),
    });
    const text = await res.text();
    let json: any;
    try {
      json = JSON.parse(text);
    } catch {
      json = text;
    }
    return { status: res.status, body: json };
  }

  /** Pays a fake checkout and delivers the resulting webhooks. */
  async function pay(checkoutId: string, email?: string) {
    const events = fake.completeCheckout(checkoutId, email);
    for (const e of events) await processCreemEvent(instance.ctx, e as CreemEvent);
    return events;
  }

  return { ...instance, fake, tracker, api, pay };
}
