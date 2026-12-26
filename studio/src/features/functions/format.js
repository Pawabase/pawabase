/** *code* laid out by Prettier, and where *cursor* ends up. Null when it cannot be read as TypeScript yet. Loaded on first use. */
export async function formatted(code, cursor = 0) {
  const [{ formatWithCursor }, typescript, estree] = await Promise.all([import("prettier/standalone"), import("prettier/plugins/typescript"), import("prettier/plugins/estree")]);
  try {
    const made = await formatWithCursor(code, { cursorOffset: cursor, parser: "typescript", plugins: [typescript, estree], printWidth: 100 });
    return { code: made.formatted, cursor: Math.max(0, made.cursorOffset) };
  } catch {
    return null;
  }
}
