/**
 * `node:async_hooks`: the parts that carry a value along with a request.
 *
 * In Node many requests share a program, so the value has to follow each of them. Here one call has
 * a sandbox to itself, so the store that was set last is always the call's own.
 */
export class AsyncLocalStorage {
  run(store, work, ...args) {
    const before = this.store;
    this.store = store;
    const back = () => {
      this.store = before;
    };
    try {
      const made = work(...args);
      if (typeof made?.then === "function") return made.finally(back);
      back();
      return made;
    } catch (error) {
      back();
      throw error;
    }
  }
  exit(work, ...args) {
    return this.run(undefined, work, ...args);
  }
  enterWith(store) {
    this.store = store;
  }
  getStore() {
    return this.store;
  }
  disable() {
    this.store = undefined;
  }
}

/** Remembers where work came from. There is only one place here, so it just runs the work. */
export class AsyncResource {
  runInAsyncScope(work, self, ...args) {
    return work.apply(self, args);
  }
  static bind(work) {
    return work;
  }
  emitDestroy() {
    return this;
  }
}
