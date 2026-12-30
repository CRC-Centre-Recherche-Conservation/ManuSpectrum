/**
 * The select2 settings of a searchable choice list: *options* (`[{value,
 * text}]`) after an empty entry that stands for the placeholder. An option
 * whose value is empty is dropped, the empty entry is added here.
 */
export const pickerConfig = (options, placeholder) => ({
    data: [
        { id: "", text: "" },
        ...options
            .filter(({ value }) => value !== "")
            .map(({ value, text }) => ({ id: value, text })),
    ],
    placeholder,
    minimumResultsForSearch: 0,
});
