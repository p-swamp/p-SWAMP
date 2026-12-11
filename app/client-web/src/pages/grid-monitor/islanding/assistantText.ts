/**
 * The first sentence of the alarm assistant's text: what the alarm list shows
 * of it. A sentence ends at `.`, `!` or `?` followed by a space or the end, so
 * a number such as 49.98 Hz does not end one. Without an end yet (the text is
 * still being written), all of it.
 */
export function firstSentence(text: string): string {
  const trimmed = text.trim()
  const end = /[.!?](?=\s|$)/.exec(trimmed)
  return end ? trimmed.slice(0, end.index + 1) : trimmed
}
