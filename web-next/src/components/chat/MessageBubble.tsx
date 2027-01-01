import type { Message } from "@/api/types";
import { cn } from "@/lib/utils";
import { formatTs } from "@/lib/format";

export function MessageBubble({ msg }: { msg: Message }) {
  const outgoing = msg.sender === "seller" || msg.sender === "bot";
  return (
    <div className={cn("flex flex-col", outgoing ? "items-end" : "items-start")}>
      <div
        className={cn(
          "max-w-[75%] whitespace-pre-wrap break-words rounded-2xl px-3.5 py-2 text-sm",
          outgoing
            ? "rounded-br-sm bg-primary text-primary-foreground"
            : "rounded-bl-sm bg-muted text-foreground"
        )}
      >
        {msg.body}
      </div>
      <div className="mt-0.5 px-1 text-[10px] text-muted-foreground">
        {msg.sender === "bot" ? "AI · " : ""}
        {formatTs(msg.ts)}
      </div>
    </div>
  );
}
