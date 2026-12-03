/** A place on a zone's outline a tag may sit at, in layer pixels, and which way the tag extends from it. */
export interface TagCandidate {
    x: number;
    y: number;
    /** `left`: the tag's left edge is on the point (it extends right); `right`: its right edge is. */
    alignX: "left" | "right";
    /** `above`: the tag sits over the point; `below`: under it. */
    alignY: "above" | "below";
}

/** A tag to place: its size and its candidates, the preferred one first. */
export interface TagInput {
    id: string;
    width: number;
    height: number;
    candidates: readonly TagCandidate[];
}

/** Where a tag ends: its top-left corner in layer pixels and the candidate it was placed on. */
export interface TagPlacement {
    x: number;
    y: number;
    candidate: number;
}

/** Pixels between a tag and its point, and between two tags. */
export const TAG_GAP = 2;

interface Box {
    x: number;
    top: number;
    width: number;
    height: number;
}

function boxAt(tag: TagInput, at: TagCandidate, gap: number): Box {
    return {
        x: at.alignX === "left" ? at.x : at.x - tag.width,
        top: at.alignY === "above" ? at.y - tag.height - gap : at.y + gap,
        width: tag.width,
        height: tag.height,
    };
}

function meets(a: Box, b: Box, gap: number): boolean {
    return (
        a.x < b.x + b.width + gap &&
        b.x < a.x + a.width + gap &&
        a.top < b.top + b.height + gap &&
        b.top < a.top + a.height + gap
    );
}

/**
 * Places each tag on one of its candidates so that no two tags meet (a
 * `gap` stays between them). Tags go in reading order of their first
 * candidate (top to bottom, then left to right, then by id); each takes its
 * first candidate whose box meets no box already placed. A tag with no free
 * candidate keeps its first one and moves down under what it meets. A tag
 * with no size meets nothing. A tag without candidates is left out.
 */
export function placeTags(
    tags: readonly TagInput[],
    gap = TAG_GAP,
): Map<string, TagPlacement> {
    const ordered = tags
        .filter((tag) => tag.candidates.length > 0)
        .sort(
            (a, b) =>
                a.candidates[0].y - b.candidates[0].y ||
                a.candidates[0].x - b.candidates[0].x ||
                (a.id < b.id ? -1 : a.id > b.id ? 1 : 0),
        );
    const placed: Box[] = [];
    const result = new Map<string, TagPlacement>();
    for (const tag of ordered) {
        if (tag.width <= 0 || tag.height <= 0) {
            const box = boxAt(tag, tag.candidates[0], gap);
            result.set(tag.id, { x: box.x, y: box.top, candidate: 0 });
            continue;
        }
        const boxes = tag.candidates.map((at) => boxAt(tag, at, gap));
        let index = boxes.findIndex(
            (candidate) =>
                !placed.some((other) => meets(candidate, other, gap)),
        );
        const box = { ...boxes[Math.max(index, 0)] };
        if (index < 0) {
            index = 0;
            let blocking = placed.find((other) => meets(box, other, gap));
            while (blocking) {
                box.top = blocking.top + blocking.height + gap;
                blocking = placed.find((other) => meets(box, other, gap));
            }
        }
        placed.push(box);
        result.set(tag.id, { x: box.x, y: box.top, candidate: index });
    }
    return result;
}
