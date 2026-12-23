MEMORY { APP (rwx) : ORIGIN = 0, LENGTH = 0x20000 }

ENTRY(_start)

SECTIONS
{
  .entry : { KEEP(*(.entry)) } > APP
  .text : { *(.text .text.*) } > APP
  .rodata : { *(.rodata .rodata.*) } > APP
  .data : { *(.data .data.*) *(.bss .bss.* COMMON) } > APP
  /DISCARD/ : { *(.ARM.exidx .ARM.exidx.* .ARM.extab .ARM.extab.*) }
}

ASSERT(ADDR(.entry) == 0 && SIZEOF(.entry) > 0, "_start must come first");
