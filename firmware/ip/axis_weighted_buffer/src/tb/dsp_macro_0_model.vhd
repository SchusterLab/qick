-- Behavioural stand-in for the dsp_macro_0 core of axis_weighted_buffer, for simulation only:
-- P = A*B + C (signed 16 x 16, 48-bit result) with 4 clocks of latency from A and B to P
-- (A and B registered twice, then M and P registers), as configured in dsp_macro_0.xci.
-- Vivado's own simulation model of the core can be used instead (see run_*.sh).
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity dsp_macro_0 is
  port (
    CLK : in  std_logic;
    CE  : in  std_logic;
    A   : in  std_logic_vector(15 downto 0);
    B   : in  std_logic_vector(15 downto 0);
    C   : in  std_logic_vector(47 downto 0);
    P   : out std_logic_vector(47 downto 0)
    );
end dsp_macro_0;

architecture behav of dsp_macro_0 is
  signal a1, a2, b1, b2 : signed(15 downto 0) := (others => '0');
  signal m              : signed(31 downto 0) := (others => '0');
  signal p_r            : signed(47 downto 0) := (others => '0');
begin
  process (CLK)
  begin
    if rising_edge(CLK) then
      if CE = '1' then
        a1  <= signed(A);
        b1  <= signed(B);
        a2  <= a1;
        b2  <= b1;
        m   <= a2 * b2;
        p_r <= resize(m, 48) + signed(C);
      end if;
    end if;
  end process;
  P <= std_logic_vector(p_r);
end behav;
