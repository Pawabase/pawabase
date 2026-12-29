/**
 * Adds to the browser versions of Node's modules what they lack.
 *
 * Only what npm packages were seen to need. Importing this file is enough.
 */
import stream from "stream-browserify";
import url from "url";
import util from "util";

Object.assign(util, { TextEncoder, TextDecoder });
util.promisify ??=
  (work) =>
  (...args) =>
    new Promise((done, fail) =>
      work(...args, (error, value) => (error ? fail(error) : done(value))),
    );
util.types ??= {};
util.types.isUint8Array ??= (value) => value instanceof Uint8Array;
Object.assign(url, {
  URL,
  URLSearchParams,
  fileURLToPath: (value) => new URL(value).pathname,
  pathToFileURL: (value) => new URL(`file://${value}`),
});
stream.promises ??= {
  pipeline: (...parts) =>
    new Promise((done, fail) =>
      stream.pipeline(...parts, (error) => (error ? fail(error) : done())),
    ),
};
