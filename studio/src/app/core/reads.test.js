import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { changed, every, forgetReads, hold, readOnce } from "./reads";

beforeEach(() => { vi.useFakeTimers(); forgetReads(); });
afterEach(() => vi.useRealTimers());

describe("reads", () => {
  it("asks once for what two want at the same time, and again only when it is old", async () => {
    const fetcher = vi.fn(async () => fetcher.mock.calls.length);
    expect(await Promise.all([readOnce("a", fetcher), readOnce("a", fetcher)])).toEqual([1, 1]);
    expect(await readOnce("a", fetcher)).toBe(1);
    vi.advanceTimersByTime(11_000);
    expect(await readOnce("a", fetcher)).toBe(2);
  });

  it("reads again after a write, also when the read had begun before it", async () => {
    let answer;
    const slow = readOnce("b", () => new Promise((resolve) => { answer = resolve; }));
    await Promise.resolve();
    changed();
    const after = readOnce("b", async () => "new");
    answer("old");
    expect(await after).toBe("new");
    expect(await slow).toBe("new");
    expect(await readOnce("b", async () => "newer")).toBe("new");
  });

  it("does not keep a failure", async () => {
    await expect(readOnce("c", async () => { throw new Error("down"); })).rejects.toThrow("down");
    expect(await readOnce("c", async () => "up")).toBe("up");
  });

  it("shows an answer that came another way", async () => {
    hold("d", 5);
    expect(await readOnce("d", async () => 6)).toBe(5);
  });

  it("repeats work until it is stopped, one at a time", async () => {
    const work = vi.fn(async () => {});
    const stop = every(1000, work);
    await vi.advanceTimersByTimeAsync(3500);
    expect(work).toHaveBeenCalledTimes(3);
    stop();
    await vi.advanceTimersByTimeAsync(5000);
    expect(work).toHaveBeenCalledTimes(3);
  });
});
