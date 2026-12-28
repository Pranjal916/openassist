/* `/settings/data`, "Data": what leaves this machine and what is kept on it. Export (`#export`), Backup (`#backup`) and Restore (`#restore`), how long runs and their traces are
 * kept (`#log-retention`) and whether the full text of each run is kept in History (`#keep-text`). Each row is read live; the rows are `Export`, `Backup`, `Retention`. */
import { api } from "../../kernel/lib/api";
import { useResource } from "../../kernel/lib/useResource";
import { Page } from "../../kernel/ui/kit";
import { Loaded } from "../../kernel/ui/State";
import { useAnchor } from "../../kernel/lib/anchor";
import { BackupRows } from "./Backup";
import { ExportRow } from "./Export";
import { Group, type SettingsPayload } from "./parts";
import { LogRetentionRow, RetentionRow } from "./Retention";
import { useSave } from "./saved";

export default function DataSettings() {
  const settings = useResource<SettingsPayload>(() => api<SettingsPayload>("/settings"), []);
  const byKey = new Map((settings.data?.settings || []).map((s) => [s.key, s]));
  const { save, toast } = useSave(settings.reload, byKey);
  useAnchor(Boolean(settings.data));
  const retention = byKey.get("retention.days");
  const logs = byKey.get("retention.logs_days");
  return (
    <Page title="Data">
      <div className="max-w-[var(--measure)]">
        <Loaded resource={settings} skeleton={6}>
          {() => (
            <Group label="data">
              <ExportRow />
              <BackupRows />
              {logs ? <LogRetentionRow row={logs} save={save} /> : null}
              {retention ? <RetentionRow row={retention} save={save} /> : null}
            </Group>
          )}
        </Loaded>
      </div>
      {toast}
    </Page>
  );
}
