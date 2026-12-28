/* Images in a message: picked or pasted into the composer, sent with the words as `data:` URLs, and drawn small on the question.
 * The server checks them again (type, 3.75 MB, four at most) and refuses a model that takes none (`core/sessions/images.py`); this side says so first. */
import { useRef } from "react";

import { API_BASE } from "../../kernel/lib/api";
import { Icon } from "../../kernel/ui/Icon";

export const IMAGE_TYPES = ["image/png", "image/jpeg", "image/gif", "image/webp"];
/** 3.75 MiB, so the image's base64 is at most 5 MiB: the provider's limit counts the encoded string (`core/config/wire.py`). */
export const IMAGE_BYTES_MAX = (5 * 1024 * 1024 * 3) / 4;
export const IMAGES_MAX = 4;

function dataUrl(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });
}

/** `files` added to `held`, as data URLs, with the sentence for any left out. */
export async function addImages(held: string[], files: File[]): Promise<{ images: string[]; refused: string | null }> {
  const images = [...held];
  let refused: string | null = null;
  for (const file of files) {
    if (!IMAGE_TYPES.includes(file.type)) refused = `${file.name || "That file"} is not a PNG, JPEG, GIF or WebP image.`;
    else if (file.size > IMAGE_BYTES_MAX) refused = `${file.name || "That image"} is over 3.75 MB, the most an image can be (5 MB once encoded for the model).`;
    else if (images.length >= IMAGES_MAX) refused = `A message can carry ${IMAGES_MAX} images at most.`;
    else images.push(await dataUrl(file));
  }
  return { images, refused };
}

/** Where a kept image of a chat is read from (`GET /sessions/{id}/images/{image_id}`). */
export function imageSrc(session: string, id: number): string {
  return `${API_BASE}/sessions/${encodeURIComponent(session)}/images/${id}`;
}

/** The round button beside the model pill that opens the file picker. */
export function AttachButton({ onFiles, disabled = false }: { onFiles: (files: File[]) => void; disabled?: boolean }) {
  const input = useRef<HTMLInputElement>(null);
  return (
    <>
      <input ref={input} type="file" accept={IMAGE_TYPES.join(",")} multiple hidden data-testid="attach-input"
        onChange={(e) => { onFiles(Array.from(e.target.files ?? [])); e.target.value = ""; }} />
      <button type="button" aria-label="attach an image" title="Attach an image (or paste one)" disabled={disabled}
        onClick={() => input.current?.click()}
        className="grid size-9 max-nav:size-11 shrink-0 cursor-pointer place-items-center rounded-full border-0 bg-transparent text-fg-dim
                   hover:enabled:bg-surface-2 disabled:cursor-default disabled:opacity-50">
        <Icon name="upload" size={16} />
      </button>
    </>
  );
}

/** Small images in a row; with `onRemove`, each has a button that takes it out of the message. */
export function Thumbs({ srcs, onRemove }: { srcs: string[]; onRemove?: (index: number) => void }) {
  if (!srcs.length) return null;
  return (
    <div data-testid="thumbs" className="flex flex-wrap gap-2 py-1">
      {srcs.map((src, index) => (
        <span key={`${index}-${src.slice(-16)}`} className="relative inline-block">
          <a href={src} target="_blank" rel="noreferrer">
            <img src={src} alt={`image ${index + 1}`} className="block size-16 rounded-in border border-line object-cover" />
          </a>
          {onRemove ? (
            <button type="button" aria-label={`remove image ${index + 1}`} onClick={() => onRemove(index)}
              className="absolute -right-1.5 -top-1.5 grid size-5 cursor-pointer place-items-center rounded-full border border-line bg-surface p-0 text-fg-dim">
              <Icon name="close" size={12} />
            </button>
          ) : null}
        </span>
      ))}
    </div>
  );
}
