MEMORY { UI (rwx) : ORIGIN = 0, LENGTH = 0x10000 }

ENTRY(ui_main)

SECTIONS
{
  .entry : { KEEP(*(.entry)) } > UI
  .text : { *(.text .text.*) } > UI
  .rodata : { *(.rodata .rodata.*) } > UI
  .data : { *(.data .data.*) *(.bss .bss.* COMMON) } > UI
  /DISCARD/ : { *(.ARM.exidx .ARM.exidx.* .ARM.extab .ARM.extab.*) }
}

ASSERT(ADDR(.entry) == 0 && SIZEOF(.entry) > 0, "ui_main must come first");
