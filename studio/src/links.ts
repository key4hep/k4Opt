/** Whether a click follows a link on this page: with a key held, the browser opens it elsewhere. */
export const isPlain = ({
  button,
  metaKey,
  ctrlKey,
  shiftKey,
  altKey,
}: Pick<MouseEvent, "button" | "metaKey" | "ctrlKey" | "shiftKey" | "altKey">) =>
  button === 0 && !metaKey && !ctrlKey && !shiftKey && !altKey;

/** Go where a link leads without loading the page anew. */
export function follow(event: Pick<Event, "preventDefault">, go: () => void) {
  event.preventDefault();
  go();
}
