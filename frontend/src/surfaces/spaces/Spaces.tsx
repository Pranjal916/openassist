/* Spaces: `/spaces` is the index (the spaces the owner has and the templates a new one starts from), `/spaces/new` the page that asks for one, and
 * `/spaces/<name>/...` one installed space (`SpacePage`) with its tabs. The rail draws a row for each space from `GET /spaces` (`kernel/lib/spaces.ts`). */
import { Navigate, Route, Routes } from "react-router-dom";

import Index from "./Index";
import NewSpace from "./NewSpace";
import SpacePage from "./SpacePage";
import { PATH } from "./words";

export default function Spaces() {
  return (
    <Routes>
      <Route index element={<Index />} />
      <Route path="new" element={<NewSpace />} />
      <Route path=":name/*" element={<SpacePage />} />
      <Route path="*" element={<Navigate to={PATH.spaces} replace />} />
    </Routes>
  );
}
