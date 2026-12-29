/**
 * The part of `node:crypto` that signs, hashes and makes random values, on `@noble/hashes`.
 *
 * Encrypting is `crypto.subtle`, which the sandbox has itself. What needs a private or public key in
 * Node's own form is refused with a hint at what to use instead.
 */
import { hmac } from "@noble/hashes/hmac";
import { md5, ripemd160, sha1 } from "@noble/hashes/legacy";
import { pbkdf2 } from "@noble/hashes/pbkdf2";
import { scrypt } from "@noble/hashes/scrypt";
import { sha256, sha384, sha512, sha512_256 } from "@noble/hashes/sha2";
import { hkdf } from "@noble/hashes/hkdf";
import buffer from "buffer";

const { Buffer } = buffer;
/** The hashes by the names Node knows them by. */
const KINDS = {
  md5,
  sha1,
  sha256,
  sha384,
  sha512,
  "sha512-256": sha512_256,
  ripemd160,
  rmd160: ripemd160,
};
/** Finds a hash however its name is written: `SHA-256`, `RSA-SHA256`, `sha256`. */
const kind = (name) =>
  KINDS[
    String(name)
      .toLowerCase()
      .replace(/^rsa-/, "")
      .replace(/^sha-(?=\d)/, "sha")
  ] ??
  (() => {
    throw new Error(`Unknown hash "${name}"`);
  })();
/** Whatever Node takes as bytes, as bytes: text, a buffer, any view of one, or a key. */
const bytes = (value, encoding) =>
  typeof value === "string"
    ? Buffer.from(value, encoding)
    : ArrayBuffer.isView(value)
      ? new Uint8Array(value.buffer, value.byteOffset, value.byteLength)
      : new Uint8Array(value?.secret ?? value);

/** What `createHash` and `createHmac` give: `update` as often as needed, then `digest`. */
class Digest {
  constructor(state) {
    this.state = state;
  }
  update(value, encoding) {
    this.state.update(bytes(value, encoding));
    return this;
  }
  digest(encoding) {
    const made = Buffer.from(this.state.digest());
    return encoding && encoding !== "buffer" ? made.toString(encoding) : made;
  }
  copy() {
    return new Digest(this.state.clone());
  }
}
/** Fills a buffer with random values. */
const filled = (view) => {
  const raw = new Uint8Array(view.buffer ?? view, view.byteOffset ?? 0, view.byteLength);
  // `getRandomValues` fills 65,536 bytes at once and no more.
  for (let at = 0; at < raw.length; at += 65536)
    globalThis.crypto.getRandomValues(raw.subarray(at, at + 65536));
  return view;
};
/** Turns `work` into its form with a callback as the last argument. */
const later =
  (work) =>
  (...args) => {
    const done = args.pop();
    let made;
    try {
      made = work(...args);
    } catch (error) {
      return void queueMicrotask(() => done(error));
    }
    queueMicrotask(() => done(null, made));
  };
const randomBytes = (size, done) =>
  done ? later(randomBytes)(size, done) : filled(Buffer.alloc(size));
const pbkdf2Sync = (secret, salt, c, dkLen, digest) =>
  Buffer.from(pbkdf2(kind(digest), bytes(secret), bytes(salt), { c, dkLen }));
const scryptSync = (
  secret,
  salt,
  dkLen,
  { N = 16384, r = 8, p = 1, cost, blockSize, parallelization } = {},
) =>
  Buffer.from(
    scrypt(bytes(secret), bytes(salt), {
      N: cost ?? N,
      r: blockSize ?? r,
      p: parallelization ?? p,
      dkLen,
    }),
  );

/**
 * A random whole number from `low` up to but not including `high`.
 *
 * Numbers past the last whole multiple of the range are thrown away and drawn again: without that,
 * the low numbers would come up more often.
 */
function randomInt(low, high, done) {
  if (typeof high !== "number") [low, high, done] = [0, low, high];
  const range = high - low,
    limit = 2 ** 48 - (2 ** 48 % range);
  let found;
  do found = randomBytes(6).readUIntBE(0, 6);
  while (found >= limit);
  return done
    ? void queueMicrotask(() => done(null, low + (found % range)))
    : low + (found % range);
}
/** Compares without stopping at the first difference: how long it takes says nothing about where. */
function timingSafeEqual(a, b) {
  const [x, y] = [bytes(a), bytes(b)];
  if (x.length !== y.length) throw new RangeError("Input buffers must have the same byte length");
  let differs = 0;
  for (let i = 0; i < x.length; i += 1) differs |= x[i] ^ y[i];
  return differs === 0;
}
/** A secret key as Node wraps one. */
class KeyObject {
  constructor(secret) {
    this.type = "secret";
    this.secret = secret;
    this.symmetricKeySize = secret.length;
  }
  export() {
    return Buffer.from(this.secret);
  }
}
/** What cannot be done here, saying what can. */
const elsewhere = (name) => () => {
  throw new Error(
    `Functions cannot use crypto.${name}. Use crypto.subtle, or the "jose" package for tokens.`,
  );
};

export default {
  createHash: (name) => new Digest(kind(name).create()),
  createHmac: (name, key) => new Digest(hmac.create(kind(name), bytes(key))),
  getHashes: () => Object.keys(KINDS),
  getCiphers: () => [],
  randomBytes,
  randomInt,
  timingSafeEqual,
  KeyObject,
  randomFillSync: filled,
  randomFill: later(filled),
  randomUUID: () => globalThis.crypto.randomUUID(),
  getRandomValues: (view) => filled(view),
  createSecretKey: (key, encoding) => new KeyObject(bytes(key, encoding)),
  pbkdf2Sync,
  pbkdf2: later(pbkdf2Sync),
  scryptSync,
  scrypt: later(scryptSync),
  hkdfSync: (name, key, salt, info, size) => {
    const made = hkdf(kind(name), bytes(key), bytes(salt), bytes(info), size);
    return made.buffer.slice(made.byteOffset, made.byteOffset + made.length);
  },
  ...Object.fromEntries(
    [
      "createSign",
      "createVerify",
      "createCipheriv",
      "createDecipheriv",
      "createPrivateKey",
      "createPublicKey",
      "createDiffieHellman",
      "createECDH",
      "generateKeyPair",
      "generateKeyPairSync",
      "sign",
      "verify",
      "publicEncrypt",
      "privateDecrypt",
    ].map((name) => [name, elsewhere(name)]),
  ),
  get webcrypto() {
    return globalThis.crypto;
  },
  get subtle() {
    return globalThis.crypto.subtle;
  },
  constants: {},
};
