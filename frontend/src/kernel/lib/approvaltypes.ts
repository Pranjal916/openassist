/* `Preview`, `Risk`, `Approval`, `DecideResult` and `HistoryPage` live in `contract/wire.ts`
 * (what `GET /api/v1/approvals` puts on the wire); re-exported here. */
export type { Approval, DecideResult, HistoryPage, Preview, Risk } from "../../contract/wire";
