import { useEffect, useState } from "react";
import { Sparkles } from "lucide-react";
import { toast } from "sonner";

import { usePrompt, usePromptActions, useRedraft } from "@/api/hooks";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";

/**
 * Testing knob: edit the LLM draft system prompt + model, then regenerate.
 * When `threadId` is set, "Generate new draft" re-drafts that thread live.
 */
export function PromptEditor({
  open,
  onClose,
  threadId,
}: {
  open: boolean;
  onClose: () => void;
  threadId?: string | null;
}) {
  const { data: settings } = usePrompt();
  const { save, reset } = usePromptActions();
  const redraft = useRedraft();
  const [text, setText] = useState("");
  const [model, setModel] = useState("");

  useEffect(() => {
    if (open && settings) {
      setText(settings.draft_system_prompt);
      setModel(settings.draft_model);
    }
  }, [open, settings]);

  const onGenerate = async () => {
    if (!threadId) return;
    try {
      await redraft.mutateAsync({ id: threadId, prompt: text, model });
      toast.success("Generated a new draft for this thread.");
    } catch (e) {
      toast.error("Generate failed", { description: String(e) });
    }
  };

  return (
    <Dialog open={open} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-h-[90vh] max-w-2xl gap-0 overflow-hidden p-0">
        <DialogHeader className="flex-row items-center gap-2 space-y-0 border-b px-5 py-3">
          <DialogTitle>🧪 Draft prompt</DialogTitle>
          <Badge variant="secondary" className="text-[10px]">
            TESTING
          </Badge>
        </DialogHeader>

        <div className="overflow-auto p-5">
          <Label className="mb-1.5 block text-xs font-bold uppercase tracking-wide text-muted-foreground">
            System prompt sent to the LLM
          </Label>
          <Textarea
            value={text}
            onChange={(e) => setText(e.target.value)}
            rows={9}
            className="font-mono text-[13px] leading-relaxed"
          />
          <div className="mt-3">
            <Label className="mb-1.5 block text-xs font-bold uppercase tracking-wide text-muted-foreground">
              Model
            </Label>
            <Select value={model} onValueChange={setModel}>
              <SelectTrigger className="h-9 w-64">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {(settings?.models ?? []).map((m) => (
                  <SelectItem key={m} value={m}>
                    {m}
                    {m === settings?.default_draft_model ? " (default)" : ""}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
        </div>

        <DialogFooter className="flex-wrap items-center gap-2 border-t px-5 py-3 sm:justify-start">
          <Button onClick={onGenerate} disabled={!threadId || redraft.isPending} className="gap-2">
            <Sparkles className="h-4 w-4" />
            {redraft.isPending ? "Generating…" : "Generate new draft"}
          </Button>
          <Button
            variant="secondary"
            onClick={() =>
              save.mutate(
                { draft_system_prompt: text, draft_model: model },
                { onSuccess: () => toast.success("Prompt saved") }
              )
            }
            disabled={save.isPending}
          >
            💾 Save prompt
          </Button>
          <Button
            variant="secondary"
            onClick={() =>
              reset.mutate(undefined, {
                onSuccess: (s) => {
                  setText(s.draft_system_prompt);
                  setModel(s.draft_model);
                  toast.success("Reset to default");
                },
              })
            }
            disabled={reset.isPending}
          >
            ↩ Reset to default
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
