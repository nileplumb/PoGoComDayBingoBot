// Generates config/form_ids.json (Game Master form name -> numeric form id used in UICONS filenames)
// from @na-ji/pogo-protos. Run once, and again when new forms appear:
//
//     npm install @na-ji/pogo-protos
//     node tools/gen_form_ids.mjs > config/form_ids.json
//
// NOTE: written from the package's documented shape but NOT run in the development sandbox
// (no network). If it reports that it cannot find the Form enum, inspect the package exports.
import { createRequire } from "node:module";
const require = createRequire(import.meta.url);
const protos = require("@na-ji/pogo-protos");

const root = protos.POGOProtos ?? protos;
const form =
  root?.Rpc?.PokemonDisplayProto?.Form ??
  root?.Rpc?.Form ??
  Object.values(root?.Rpc ?? {}).find((v) => v && v.Form)?.Form;

if (!form) {
  console.error("Could not find the Form enum in @na-ji/pogo-protos; inspect its exports.");
  process.exit(1);
}

const out = {};
for (const [name, value] of Object.entries(form)) {
  if (typeof value === "number") out[name] = value;
}
console.log(JSON.stringify(out));
