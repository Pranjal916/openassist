-- Whether the owner shares a space's memory area with the rest of their chats (LLD-P3 §3, the Memory tab's Own area / Shared). 0, the default, is Own area: the
-- claims standing in the space's area note are read only by chats started in that space (the head's Pinned and About you, the people and the days are everyone's).
-- 1 is Shared: any chat may read the area as well. It is the owner's choice about a space, so it sits beside the layout and goes with the space.

ALTER TABLE space_layouts ADD COLUMN memory_shared INTEGER NOT NULL DEFAULT 0 CHECK (memory_shared IN (0, 1));
