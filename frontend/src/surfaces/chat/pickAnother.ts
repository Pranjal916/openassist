/* The way a card in the thread asks for the model picker's sheet. Chat owns the sheet (`Chat.tsx`: a menu asked for with no pill is the sheet, on a desk and a phone alike), so a
 * failed turn that says "pick another model" asks through this and draws the button only where there is a sheet to open: no dead click. */
import { createContext, useContext } from "react";

export const PickAnotherModel = createContext<(() => void) | null>(null);

export function usePickAnotherModel(): (() => void) | null {
  return useContext(PickAnotherModel);
}
