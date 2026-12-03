// @vitest-environment jsdom
// The time zone picker (1.6.7): picked from a list, the usual zones first, every other zone under its region with its
// offset; a text field only where the browser cannot list zones.
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { TimeZonePick, utcOffset } from "./TimeZonePick";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const groupOf = (option: HTMLElement) => (option.parentElement as HTMLOptGroupElement).label;

describe("time zone picker", () => {
  it("FY-WEB-1191 every zone is one click away: the usual ones first, the rest by region with the offset", () => {
    const onChange = vi.fn();
    render(<TimeZonePick id="tz" value="Asia/Taipei" onChange={onChange} />);
    const select = screen.getByRole("combobox") as HTMLSelectElement;
    expect(select.value).toBe("Asia/Taipei");
    // Other zones are listed even while one is chosen (a text field with suggestions showed only the typed one). UTC is
    // in "Common" although some browsers leave it out of their list.
    expect(select.options.length).toBeGreaterThan(300);
    const taipei = screen.getByRole("option", { name: "Asia/Taipei (UTC+08:00)" });
    expect(groupOf(taipei)).toBe("Common");
    expect(groupOf(screen.getByRole("option", { name: "UTC (UTC+00:00)" }))).toBe("Common");
    expect(groupOf(screen.getByRole("option", { name: "Asia/Tokyo (UTC+09:00)" }))).toBe("Asia");
    expect(groupOf(screen.getByRole("option", { name: /^Europe\/Berlin \(UTC\+0[12]:00\)$/ }))).toBe("Europe");
    // A zone in "Common" is not listed a second time under its region.
    expect(screen.getAllByRole("option", { name: /^Asia\/Taipei / })).toHaveLength(1);
    fireEvent.change(select, { target: { value: "Asia/Tokyo" } });
    expect(onChange).toHaveBeenCalledWith("Asia/Tokyo");
  });

  it("FY-WEB-1192 a stored zone the list lacks stays chosen, and a browser that cannot list zones gets a text field", () => {
    render(<TimeZonePick id="tz" value="Etc/GMT-3" onChange={() => {}} />);
    expect((screen.getByRole("combobox") as HTMLSelectElement).value).toBe("Etc/GMT-3");
    expect(utcOffset("Etc/GMT-3")).toBe("UTC+03:00");
    expect(utcOffset("No/Such_Zone")).toBe("");
    cleanup();
    vi.spyOn(Intl as unknown as { supportedValuesOf: () => string[] }, "supportedValuesOf").mockImplementation(() => []);
    const onChange = vi.fn();
    render(<TimeZonePick id="tz" value="UTC" onChange={onChange} />);
    const field = screen.getByRole("textbox") as HTMLInputElement;
    fireEvent.change(field, { target: { value: "Europe/Paris" } });
    expect(onChange).toHaveBeenCalledWith("Europe/Paris");
  });
});
