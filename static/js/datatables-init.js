document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll("table[data-datatable]").forEach((table) => {
    const pageLength = Number(table.dataset.pageLength) || 10;
    const dateColumn = Number(table.dataset.dateColumn) || 0;
    const amountColumn = Number(table.dataset.amountColumn);

    const dataTable = new DataTable(table, {
      pageLength,
      lengthMenu: [5, 10, 25, 50],
      order: [[dateColumn, "desc"]],
      columnDefs: [
        { targets: dateColumn, className: "transaction-date" },
        { targets: amountColumn, className: "transaction-amount" },
      ],
      layout: {
        topStart: "pageLength",
        topEnd: {
          search: {
            placeholder: "Search transactions",
          },
        },
        bottomStart: "info",
        bottomEnd: "paging",
      },
      language: {
        emptyTable: "No transactions yet.",
        zeroRecords: "No matching transactions found.",
      },
    });

    const sortSelect = table.closest("[data-datatable-wrapper]")?.querySelector("[data-datatable-sort]");
    sortSelect?.addEventListener("change", () => {
      const [column, direction] = sortSelect.value.split("|");
      dataTable.order([[Number(column), direction]]).draw();
    });
  });
});
