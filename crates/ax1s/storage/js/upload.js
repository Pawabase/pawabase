/**
 * Sends a file straight to the storage, as `Upload` of ax1s-storage says.
 *
 * @param {Blob} file
 * @param {{ part_size: number, links: string[], headers: Record<string, string> }} upload
 * @param {{ progress?: (part: number) => void, atOnce?: number, tries?: number, signal?: AbortSignal }} options
 *   `progress` gets a number from 0 to 1.
 */
export async function send(file, upload, { progress, atOnce = 4, tries = 4, signal } = {}) {
  const { links, headers, part_size: size } = upload;
  let next = 0;
  let sent = 0;

  const one = async (index) => {
    const part = file.slice(index * size, (index + 1) * size);
    for (let failures = 1; ; failures++) {
      let status = 0;
      try {
        const answer = await fetch(links[index], { method: "PUT", body: part, headers, signal });
        if (answer.ok) break;
        status = answer.status;
      } catch (error) {
        if (signal?.aborted) throw error;
      }
      // What was refused is refused again.
      const again = status === 0 || status === 408 || status === 429 || status >= 500;
      if (!again || failures >= tries) {
        throw new Error(status ? `The upload was refused with ${status}.` : "The upload failed.");
      }
      const wait = Math.min(500 * 2 ** (failures - 1), 10_000) * (0.75 + Math.random() / 4);
      await new Promise((done) => setTimeout(done, wait));
    }
    sent += part.size;
    progress?.(file.size ? sent / file.size : 1);
  };

  const work = async () => {
    while (next < links.length) await one(next++);
  };
  await Promise.all(Array.from({ length: Math.min(atOnce, links.length) }, work));
}
