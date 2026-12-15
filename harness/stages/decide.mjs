import { pathToFileURL } from "node:url";
import { join } from "node:path";

const plugin = process.argv[2];
const session = JSON.parse(process.argv[3]);
const loaded = await import(pathToFileURL(join(plugin, "evaluate.mjs")).href);
const policy = loaded.loadPolicy(join(plugin, "policy.yaml"));
const result = loaded.evaluate(session, policy);
process.stdout.write(
  JSON.stringify({
    tier: result.tier,
    effort: result.effort,
    rule: result.rule,
    stay: result.stay,
    switch: result.switch,
  }),
);
