/**
 * The path of a file as the lists show it: its folder, then its name. `field`
 * names the folder property of the row; a non-string second argument (the
 * index `Array.map` passes) leaves the default.
 */
export const pathOf = (row, field = "relative_dir") => {
    const dir = row[typeof field === "string" ? field : "relative_dir"];
    return dir ? `${dir}/${row.name}` : row.name;
};
