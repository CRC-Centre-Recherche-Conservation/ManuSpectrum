import { describe, expect, it } from "vitest";

import {
    TAG_GAP,
    placeTags,
} from "@/manuspectrum/pages/AnalysisExplorer/folio/tag-layout.ts";

import type {
    TagCandidate,
    TagInput,
} from "@/manuspectrum/pages/AnalysisExplorer/folio/tag-layout.ts";

const W = 100;
const H = 24;

function at(
    x: number,
    y: number,
    alignX: TagCandidate["alignX"] = "left",
    alignY: TagCandidate["alignY"] = "above",
): TagCandidate {
    return { x, y, alignX, alignY };
}

function tag(id: string, ...candidates: TagCandidate[]): TagInput {
    return { id, width: W, height: H, candidates };
}

function boxesOf(
    tags: TagInput[],
    placements: ReturnType<typeof placeTags>,
): { x: number; y: number }[] {
    return tags.map((entry) => placements.get(entry.id)!);
}

function anyOverlap(boxes: { x: number; y: number }[]): boolean {
    return boxes.some((a, index) =>
        boxes
            .slice(index + 1)
            .some(
                (b) =>
                    a.x < b.x + W &&
                    b.x < a.x + W &&
                    a.y < b.y + H &&
                    b.y < a.y + H,
            ),
    );
}

describe("placeTags", () => {
    it.each([
        ["left", "above", 50, 100 - H - TAG_GAP],
        ["left", "below", 50, 100 + TAG_GAP],
        ["right", "above", 50 - W, 100 - H - TAG_GAP],
        ["right", "below", 50 - W, 100 + TAG_GAP],
    ] as const)(
        "puts a free tag on its first candidate, %s edge on the point, %s it",
        (alignX, alignY, x, y) => {
            const placed = placeTags([tag("a", at(50, 100, alignX, alignY))]);
            expect(placed.get("a")).toEqual({ x, y, candidate: 0 });
        },
    );

    it("takes the second candidate of a tag whose first one meets a placed tag, without moving it", () => {
        const placed = placeTags([
            tag("a", at(0, 100)),
            tag("b", at(10, 100), at(400, 100)),
        ]);
        expect(placed.get("a")?.candidate).toBe(0);
        expect(placed.get("b")).toEqual({
            x: 400,
            y: 100 - H - TAG_GAP,
            candidate: 1,
        });
    });

    it("keeps a gap between two tags that sit side by side", () => {
        const placed = placeTags([
            tag("a", at(0, 100)),
            tag("b", at(W + TAG_GAP - 1, 100), at(500, 100)),
        ]);
        expect(placed.get("b")?.candidate).toBe(1);
    });

    it("moves a tag with no free candidate down under what it meets, on its first candidate", () => {
        const tags = [tag("a", at(0, 100)), tag("b", at(10, 100), at(20, 100))];
        const placed = placeTags(tags);
        expect(anyOverlap(boxesOf(tags, placed))).toBe(false);
        expect(placed.get("b")).toEqual({
            x: 10,
            y: 100 - H - TAG_GAP + H + TAG_GAP,
            candidate: 0,
        });
    });

    it("never overlaps five identical tags of four candidates each", () => {
        const candidates = [
            at(0, 200),
            at(200, 200),
            at(400, 200),
            at(600, 200),
        ];
        const tags = ["e", "d", "c", "b", "a"].map((id) =>
            tag(id, ...candidates),
        );
        const placed = placeTags(tags);
        expect(anyOverlap(boxesOf(tags, placed))).toBe(false);
        expect(
            ["a", "b", "c", "d"].map((id) => placed.get(id)?.candidate),
        ).toEqual([0, 1, 2, 3]);
    });

    it("answers the same whatever the order of the input", () => {
        const tags = [
            tag("m", at(0, 10), at(300, 10)),
            tag("k", at(20, 0), at(320, 0)),
            tag("z", at(0, 10), at(300, 10)),
            tag("b", at(30, 5)),
        ];
        const forward = placeTags(tags);
        const shuffled = placeTags([tags[2], tags[0], tags[3], tags[1]]);
        for (const entry of tags) {
            expect(shuffled.get(entry.id)).toEqual(forward.get(entry.id));
        }
    });

    it("lets a tag with no size meet nothing and leaves out a tag without candidates", () => {
        const placed = placeTags([
            { id: "a", width: 0, height: 0, candidates: [at(5, 5)] },
            { id: "b", width: 0, height: 0, candidates: [at(5, 5)] },
            tag("c"),
        ]);
        expect(placed.get("a")?.candidate).toBe(0);
        expect(placed.get("b")?.candidate).toBe(0);
        expect(placed.has("c")).toBe(false);
    });
});
