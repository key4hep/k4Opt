import { type ComponentProps, useCallback } from "react";
import { useDroppedFile } from "../useDroppedFile";
import { Page } from "./Page";

const LOCAL = "local.html";

/** The frame of the page that has a connection. A file of the reader's is not opened here, not even
 * looked at. */
export function PublishedPage({ children, ...page }: Omit<ComponentProps<typeof Page>, "action">) {
  const isDragging = useDroppedFile(useCallback(() => location.assign(LOCAL), []));
  return (
    <Page
      {...page}
      action={
        <a className="button primary" href={LOCAL}>
          Open your results…
        </a>
      }
    >
      {children}
      {isDragging && (
        <div className="drop">
          Your own results open on a page without any connection. Drop the file to go there.
        </div>
      )}
    </Page>
  );
}
