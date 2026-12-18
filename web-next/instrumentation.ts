/** Runs once at server start (Next 14: experimental.instrumentationHook). */
export async function register() {
  if (process.env.NEXT_RUNTIME !== "nodejs") return;
  const { assertSafeBoot } = await import("./server/session");
  await assertSafeBoot();
}
