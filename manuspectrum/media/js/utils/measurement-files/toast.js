/**
 * The timer of a toast shared by the lab workflows' tables. `show(value)` hands
 * *value* to `set` and takes it back (`set(null)`) after `ms`, a new value
 * restarting the delay; `dismiss()` takes it back at once; `stop()` cancels the
 * delay without touching what is shown (a step being disposed).
 */
export const createToaster = (set, ms) => {
    let timer = null;
    const clear = () => {
        if (timer) clearTimeout(timer);
        timer = null;
    };
    return {
        show: (value) => {
            clear();
            set(value);
            timer = setTimeout(() => {
                timer = null;
                set(null);
            }, ms);
        },
        dismiss: () => {
            clear();
            set(null);
        },
        stop: clear,
    };
};
