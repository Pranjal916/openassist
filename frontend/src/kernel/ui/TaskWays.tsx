/* A SCHEDULED TASK'S REFUSED RUN OFFERS THE CHAT'S WAY OUT: "Turn off <plugin>'s write and send tools" switches those two groups Off and runs the
 * task again, in one tap, with an Undo that puts the tools back. The chat's other way out, sending one turn without the plugin, is a turn's: a task runs the same
 * every morning, so only a setting that holds stops it being refused again. Offered only while some write or send tool is on. */
import { useState } from "react";

import { api } from "../lib/api";
import { titleOf } from "../lib/pluginName";
import { useWriteSendOff } from "../lib/writeSendOff";
import { errorText } from "./feedback";
import { Icon } from "./Icon";
import { Button } from "./kit";
import { Toast } from "./Toast";

export function TaskWays({ task, plugin }: { task: string; plugin: string }) {
  const off = useWriteSendOff(plugin);
  const [told, setTold] = useState<{ message: string; undo?: () => void } | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const title = titleOf(plugin);
  const press = async () => {
    setFailed(null);
    const done = await off.turnOff();
    if (!done) return;
    try {
      await api(`/schedule/jobs/${encodeURIComponent(task)}/run`, { method: "POST" });
      setTold({ message: `${title}’s write and send tools are off. Running it again.`, undo: () => { void done.putBack(); } });
    } catch (error) {
      setFailed(`The tools are off, but it did not start: ${errorText(error)}`);
    }
  };
  if (!off.available && !told && !failed) return null;
  return (
    <>
      <Button busy={off.busy} onClick={() => { void press(); }}
        title={`Switches ${title}’s write and send tools Off, then runs this task again. You can put them back.`}>
        <Icon name="ban" size={14} />Turn off {title}&rsquo;s write and send tools
      </Button>
      {off.failed || failed ? <span role="alert" className="text-meta text-stop">{off.failed ?? failed}</span> : null}
      {told ? (
        <Toast message={told.message} onGone={() => setTold(null)} testId="task-ways-toast" lasts={8000}
          action={told.undo ? { label: "Undo", run: () => { told.undo?.(); setTold(null); } } : undefined} />
      ) : null}
    </>
  );
}
