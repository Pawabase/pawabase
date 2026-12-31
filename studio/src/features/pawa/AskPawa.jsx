import { Button } from "@/shared/ui";
import { selfHosted } from "@/app/core/host";
import { openPawa } from "@/features/pawa/lib/state";

/** A button that asks Pawa something about what is open. Not there on an instance you run yourself, which has no Pawa. */
export function AskPawa({ message, children = "Ask Pawa", ...props }) {
  if (selfHosted()) return null;
  return <Button size="sm" {...props} onClick={() => openPawa({ message, send: true })}>{children}</Button>;
}
