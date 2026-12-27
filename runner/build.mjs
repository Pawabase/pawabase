/**
 * Bundles `src/` into one file and builds the engine around it: `dist/runner.wasm`.
 *
 * The engine runs the bundle once while it is built and keeps the memory it ends with, so every
 * sandbox starts with everything loaded.
 */
import { build } from "esbuild";
import { SpinEsbuildPlugin } from "@spinframework/build-tools/plugins/esbuild";

await build({
  entryPoints: ["./src/index.js"],
  outfile: "./build/bundle.js",
  bundle: true,
  format: "esm",
  platform: "browser",
  plugins: [
    await SpinEsbuildPlugin({
      componentize: { output: "./dist/runner.wasm", initLocation: "http://runner.localhost" },
    }),
  ],
});
