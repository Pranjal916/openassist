/* The head: today's date, the greeting that follows the hour, and the lede in one sentence. */
export function Head({ date, greeting, lede }: { date: string; greeting: string; lede: string }) {
  return (
    <header>
      <p className="m-0 text-body font-semibold text-fg-dimmer">{date}</p>
      <h1 className="text-greeting greet-in m-0 mt-1 text-fg">{greeting}</h1>
      <p className="m-0 mt-1 mb-6 min-h-6 text-ui text-fg-dim">{lede}</p>
    </header>
  );
}
