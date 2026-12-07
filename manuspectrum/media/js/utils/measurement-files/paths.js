/** The path of a file as the lists show it: its folder, then its name. */
export const pathOf = (row) =>
    row.relative_dir ? `${row.relative_dir}/${row.name}` : row.name;
