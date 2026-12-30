// Detail pages (machine, deployment; preview 2026-12-30): secondary actions sit in the header's "⋯" menu.
import { fireEvent, screen } from "@testing-library/react";

// Opens the header's "⋯" menu and returns it.
export async function openMore(label = /^(More actions|更多動作)$/): Promise<HTMLElement> {
  fireEvent.click(await screen.findByRole("button", { name: label }));
  return screen.getByRole("menu");
}
