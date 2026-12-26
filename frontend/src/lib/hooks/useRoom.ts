import { RefObject, useLayoutEffect, useRef, useState } from 'react';

/** Width of an element in em of its own font, kept current; 0 until measured. */
export function useRoom<T extends HTMLElement>(): [RefObject<T>, number] {
  const ref = useRef<T>(null);
  const [room, setRoom] = useState(0);

  useLayoutEffect(() => {
    const element = ref.current;
    if (!element) return;
    const measure = () => {
      setRoom(element.clientWidth / parseFloat(getComputedStyle(element).fontSize));
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  return [ref, room];
}
