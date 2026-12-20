`include "_qproc_defines.svh"
   
module qproc_dispatcher # (
   parameter FIFO_DEPTH     =  8 ,
   parameter IN_PORT_QTY    =  1 ,
   parameter OUT_TRIG_QTY   =  1 ,
   parameter OUT_DPORT_QTY  =  1 ,
   parameter OUT_DPORT_DW   =  4 ,
   parameter OUT_WPORT_QTY  =  1 ,
   // Free entries kept in every queue: the core is paused when fewer remain,
   // so that pushes already on their way still fit. 0: pause only on a full
   // queue (combinational, the original behaviour). Otherwise at least 5.
   parameter FIFO_GUARD     =  8 ,
   // 1: sticky late-dispatch flags. An entry is on time when it is popped in the
   // cycle its comparator first sees time_abs_r = entry time + 1 (outputs then
   // change at time_abs = entry time + 4); any other pop sets the flag of its
   // queue type and, for the first one, records the port. 0: no flags.
   parameter LATE_FLAG      =  1
)(
   input  wire          c_clk_i        ,
   input  wire          c_rst_ni       ,
   input  wire          t_clk_i        ,
   input  wire          t_rst_ni       ,
   //Port
   input  wire          core_en        ,
   input  wire          core_rst       ,
   input  wire          time_en        ,
   input  wire          time_rst       ,
   input  wire  [47:0]  c_time_ref_dt  ,
   input  wire  [47:0]  time_abs_i     ,
   input  wire          port_we        ,
   input  PORT_DT       out_port_data  ,
   output wire          all_fifo_full  ,
   output wire          some_fifo_full ,
   output wire          fifo_stall     , // pause the core (c_clk)
   output wire  [2:0]   fifo_ovf       , // sticky: a push into a full {wave, data, trigger} queue was lost
   output wire  [2:0]   t_late         , // sticky (t_clk): a {wave, data, trigger} entry was dispatched late
   output wire  [7:0]   t_late_first   , // {valid, type (0 trig, 1 data, 2 wave), port[4:0]} of the first late dispatch
   // TRIGGERS 
   output wire          port_trig_o  [OUT_TRIG_QTY] ,
   // DATA OUTPUT INTERFACE
   output wire                    port_tvalid_o[OUT_DPORT_QTY] ,
   output wire [OUT_DPORT_DW-1:0] port_tdata_o [OUT_DPORT_QTY] ,
   // WAVE OUTPUT INTERFACE
   output wire [167:0]   m_axis_tdata  [OUT_WPORT_QTY] ,
   output wire           m_axis_tvalid [OUT_WPORT_QTY] ,
   input  wire           m_axis_tready [OUT_WPORT_QTY] , 
   // DEBUG outputs
   output wire [31:0]    fifo_dt_do    , 
   output wire [31:0]    axi_fifo_do   , 
   output wire [15:0]    c_fifo_do     , 
   output wire [15:0]    t_fifo_do 
);


// FIFOS & DISPATCHER
 
// .p_type > Select between WAVE or DATA (TRIG is DATA with high address)
// .p_addr > Select Port Addr (Bit 3 select between DATA and TRIGGER (Addr 0 to 7 are Data, Addr 8 to 15 are Trigger)
// .p_time > c_fifo_time_in_r 
// .p_data > c_fifo_data_in_r
reg  [ 47:0]               time_abs_r ;
reg  [ 47:0]               time_abs_m1_r ;  // time_abs_r - 1 (LATE_FLAG)

reg  [ 47:0]               c_fifo_time_in_r ; // TIME from the CORE > To the FIFOs
reg  [167:0]               c_fifo_data_in_r ; // DATA from the CORE > To the FIFOs

wire [47:0]                t_fifo_wave_time  [OUT_WPORT_QTY-1:0]; // TIME from the FIFO > To the Comparator
wire [167:0]               t_fifo_wave_dt    [OUT_WPORT_QTY-1:0]; // DATA from the FIFO > TO the WPORT
reg  [OUT_WPORT_QTY-1:0]   wave_t_gr_r;                           // Abs Time greater than Time from W FIFO
reg  [OUT_WPORT_QTY-1:0]   wave_t_eq_r;                           // Abs Time equal to Time from W FIFO + 1
reg  [OUT_WPORT_QTY-1:0]   c_fifo_wave_push, c_fifo_wave_push_r, c_fifo_wave_push_s; 
reg  [OUT_WPORT_QTY-1:0]   wave_pop, wave_pop_prev;
reg  [OUT_WPORT_QTY-1:0]   wave_pop_r, wave_pop_r2;

wire [47:0]                t_fifo_data_time  [OUT_DPORT_QTY-1:0]; // TIME from the FIFO > To the Comparator
wire [OUT_DPORT_DW-1 :0]   t_fifo_data_dt    [OUT_DPORT_QTY-1:0]; // DATA from the FIFO > TO the DPORT
reg  [OUT_DPORT_QTY-1:0]   data_t_gr_r;                           // Abs Time greater than Time from D FIFO
reg  [OUT_DPORT_QTY-1:0]   data_t_eq_r;
reg  [OUT_DPORT_QTY-1:0]   c_fifo_data_push, c_fifo_data_push_r, c_fifo_data_push_s ; 
reg                        data_pop[OUT_DPORT_QTY], data_pop_prev[OUT_DPORT_QTY];
reg                        data_pop_r[OUT_DPORT_QTY], data_pop_r2[OUT_DPORT_QTY];

wire [47:0]                t_fifo_trig_time  [OUT_TRIG_QTY];      // TIME from the FIFO > To the Comparator
wire                       t_fifo_trig_dt    [OUT_TRIG_QTY];      // DATA from the FIFO > TO the WPORT
reg  [OUT_TRIG_QTY-1:0]    trig_t_gr_r;                           // Abs Time greater than Time from T FIFO
reg  [OUT_TRIG_QTY-1:0]    trig_t_eq_r;
reg  [OUT_TRIG_QTY-1:0]    c_fifo_trig_push, c_fifo_trig_push_r, c_fifo_trig_push_s ; 
reg                        trig_pop[OUT_TRIG_QTY], trig_pop_prev[OUT_TRIG_QTY];
reg                        trig_pop_r[OUT_TRIG_QTY], trig_pop_r2[OUT_TRIG_QTY];

(* ASYNC_REG = "TRUE" *) reg [OUT_TRIG_QTY-1:0] fifo_trig_empty_cdc;
(* ASYNC_REG = "TRUE" *) reg [OUT_TRIG_QTY-1:0] c_fifo_trig_empty ;
wire [OUT_TRIG_QTY-1:0]    t_fifo_trig_empty, c_fifo_trig_full ;
reg  [OUT_TRIG_QTY-1:0]    t_fifo_trig_empty_r;

(* ASYNC_REG = "TRUE" *) reg [OUT_DPORT_QTY-1:0] fifo_data_empty_cdc;
(* ASYNC_REG = "TRUE" *) reg [OUT_DPORT_QTY-1:0] c_fifo_data_empty ;
wire [OUT_DPORT_QTY-1:0]   t_fifo_data_empty, c_fifo_data_full ;
reg  [OUT_DPORT_QTY-1:0]   t_fifo_data_empty_r;

(* ASYNC_REG = "TRUE" *) reg [OUT_WPORT_QTY-1:0] fifo_wave_empty_cdc;
(* ASYNC_REG = "TRUE" *) reg [OUT_WPORT_QTY-1:0] c_fifo_wave_empty;
wire [OUT_WPORT_QTY-1:0]   t_fifo_wave_empty , c_fifo_wave_full ;
reg  [OUT_WPORT_QTY-1:0]   t_fifo_wave_empty_r;

wire                       dfifo_full, wfifo_full;
wire [OUT_TRIG_QTY-1:0]    c_fifo_trig_afull ;
wire [OUT_DPORT_QTY-1:0]   c_fifo_data_afull ;
wire [OUT_WPORT_QTY-1:0]   c_fifo_wave_afull ;
localparam GUARD = (FIFO_GUARD > 0 && FIFO_GUARD < 5) ? 5 : FIFO_GUARD ; // XPM prog_full limit

///////////////////////////////////////////////////////////////////////////////
/// FIFO & DISPATCHER
///////////////////////////////////////////////////////////////////////////////
assign all_tfifo_empty = &c_fifo_trig_empty ;
assign all_dfifo_empty = &c_fifo_data_empty ;
assign all_wfifo_empty = &c_fifo_wave_empty ;
assign all_fifo_empty  = all_tfifo_empty & all_dfifo_empty & all_wfifo_empty ;   

assign all_tfifo_full = &c_fifo_trig_full ;
assign all_dfifo_full = &c_fifo_data_full ;
assign all_wfifo_full = &c_fifo_wave_full ;
assign all_fifo_full  = all_dfifo_full & all_wfifo_full & all_tfifo_full;   

assign tfifo_full = |c_fifo_trig_full ;
assign dfifo_full = |c_fifo_data_full ; 
assign wfifo_full = |c_fifo_wave_full ; 
assign some_fifo_full = tfifo_full | dfifo_full | wfifo_full ;

// Pause request. With a guard, registered (no combinational path from the
// queue flags to the core enable); the guard covers the pushes in flight.
generate
   if (GUARD > 0) begin : STALL_GUARD
      reg some_fifo_afull_r;
      always_ff @(posedge c_clk_i, negedge c_rst_ni)
         if (!c_rst_ni) some_fifo_afull_r <= 1'b1;
         else           some_fifo_afull_r <= (|c_fifo_trig_afull) | (|c_fifo_data_afull) | (|c_fifo_wave_afull);
      assign fifo_stall = some_fifo_afull_r;
   end else begin : STALL_FULL
      assign fifo_stall = some_fifo_full;
   end
endgenerate

// Lost pushes: a push presented to a queue that is full ignores it.
reg [2:0] fifo_ovf_r;
always_ff @(posedge c_clk_i, negedge c_rst_ni)
   if (!c_rst_ni)     fifo_ovf_r <= 3'b000;
   else if (core_rst) fifo_ovf_r <= 3'b000;
   else               fifo_ovf_r <= fifo_ovf_r | { |(c_fifo_wave_push_s & c_fifo_wave_full),
                                                   |(c_fifo_data_push_s & c_fifo_data_full),
                                                   |(c_fifo_trig_push_s & c_fifo_trig_full) };
assign fifo_ovf = fifo_ovf_r;

// CLOCK DOMAIN CHANGE
always_ff @(posedge c_clk_i) begin
   fifo_trig_empty_cdc      <= t_fifo_trig_empty;
   fifo_data_empty_cdc      <= t_fifo_data_empty;
   fifo_wave_empty_cdc      <= t_fifo_wave_empty;
   c_fifo_trig_empty        <= fifo_trig_empty_cdc;
   c_fifo_data_empty        <= fifo_data_empty_cdc;
   c_fifo_wave_empty        <= fifo_wave_empty_cdc;
end

// (* ASYNC_REG = "TRUE" *) logic time_en_cdc, time_rst_cdc;
logic time_en_r, time_rst_r;
always_ff @(posedge t_clk_i) begin
   // time_en_cdc    <= time_en;
   // time_rst_cdc   <= time_rst;
   time_en_r      <= time_en;
   time_rst_r     <= time_rst;
end

///////////////////////////////////////////////////////////////////////////////
/// FIFO CTRL-REG
always_comb begin
   c_fifo_wave_push    = 0;
   c_fifo_data_push    = 0;
   c_fifo_trig_push    = 0;
   if (port_we)
      if (out_port_data.p_type)
         if ( out_port_data.p_addr[5] == 1'b1 ) //TRIGGER Selection Bit
            c_fifo_trig_push [out_port_data.p_addr[4:0] ] = 1'b1 ; //32 Possible Port Address
         else // DATA
            c_fifo_data_push [out_port_data.p_addr[4:0] ] = 1'b1 ; //32 Possible Port Address
      else
         c_fifo_wave_push [out_port_data.p_addr] = 1'b1 ;
   if (core_en) begin 
      c_fifo_trig_push_s = c_fifo_trig_push_r;
      c_fifo_data_push_s = c_fifo_data_push_r;
      c_fifo_wave_push_s = c_fifo_wave_push_r;
   end else begin
      c_fifo_trig_push_s = '{default:'0} ;
      c_fifo_data_push_s = '{default:'0} ;
      c_fifo_wave_push_s = '{default:'0} ;
   end
end  

always_ff @ (posedge c_clk_i, negedge c_rst_ni) begin
   if (!c_rst_ni) begin
      c_fifo_data_in_r       <= '{default:'0} ;
      c_fifo_time_in_r       <= '{default:'0} ;
      c_fifo_trig_push_r     <= '{default:'0} ;
      c_fifo_data_push_r     <= '{default:'0} ;
      c_fifo_wave_push_r     <= '{default:'0} ;
   end else if (core_rst) begin
      // A push held while the core was stopped or paused belongs to the old
      // program: drop it with the queues it was meant for (flush_i = core_rst).
      c_fifo_trig_push_r     <= '{default:'0} ;
      c_fifo_data_push_r     <= '{default:'0} ;
      c_fifo_wave_push_r     <= '{default:'0} ;
   end else if (core_en) begin
      c_fifo_trig_push_r     <= c_fifo_trig_push ;
      c_fifo_data_push_r     <= c_fifo_data_push ;
      c_fifo_wave_push_r     <= c_fifo_wave_push ;
      if (c_fifo_trig_push | c_fifo_data_push | c_fifo_wave_push) begin
         c_fifo_data_in_r       <= out_port_data.p_data ;
         //c_fifo_time_in_r       <= {16'd0, out_port_data.p_time} + c_time_ref_dt;
         c_fifo_time_in_r       <= { {16{out_port_data.p_time[31]}} , out_port_data.p_time} + c_time_ref_dt;
      end
   end
end


always_ff @ (posedge t_clk_i, negedge t_rst_ni) begin
   if (!t_rst_ni) begin
      time_abs_r           <= '{default:'0} ;
      time_abs_m1_r        <= '{default:'1} ;
      trig_pop_r           <= '{default:'0} ;
      trig_pop_r2          <= '{default:'0} ;
      data_pop_r           <= '{default:'0} ;
      data_pop_r2          <= '{default:'0} ;
      wave_pop_r           <= '{default:'0} ;
      wave_pop_r2          <= '{default:'0} ;
      t_fifo_trig_empty_r  <= '{default:'0} ;
      t_fifo_data_empty_r  <= '{default:'0} ;
      t_fifo_wave_empty_r  <= '{default:'0} ;
   end else begin
      time_abs_r           <= time_abs_i;
      time_abs_m1_r        <= time_abs_i - 1'b1;
      trig_pop_r           <= trig_pop;
      trig_pop_r2          <= trig_pop_r;
      data_pop_r           <= data_pop;
      data_pop_r2          <= data_pop_r;
      wave_pop_r           <= wave_pop;
      wave_pop_r2          <= wave_pop_r;
      t_fifo_trig_empty_r  <= t_fifo_trig_empty;
      t_fifo_data_empty_r  <= t_fifo_data_empty;
      t_fifo_wave_empty_r  <= t_fifo_wave_empty;
   end
end


///////////////////////////////////////////////////////////////////////////////
/// TRIGGER PORT
///////////////////////////////////////////////////////////////////////////////
genvar ind_tfifo;
generate
   for (ind_tfifo=0; ind_tfifo < OUT_TRIG_QTY; ind_tfifo=ind_tfifo+1) begin: TRIG_PORT
      // TRIGGER FIFO
      BRAM_FIFO_DC_2 # (
         .FIFO_DW (1+48) , 
         .FIFO_AW (FIFO_DEPTH) ,
         .AFULL_MARGIN (GUARD)
      ) trig_fifo_inst ( 
         .wr_clk_i   ( c_clk_i      ) ,
         .wr_rst_ni  ( c_rst_ni     ) ,
         .wr_en_i    ( 1'b1     ) ,
         .push_i     ( c_fifo_trig_push_s[ind_tfifo] ) ,
         .data_i     ( {c_fifo_data_in_r[0],c_fifo_time_in_r}  ) ,
         .flush_i    ( core_rst     ),
         .rd_clk_i   ( t_clk_i      ) ,
         .rd_rst_ni  ( t_rst_ni     ) ,
         .rd_en_i    ( 1'b1         ) , // was time_en_r: a pop followed by a time stop was dispatched twice
         .pop_i      ( trig_pop_r        [ind_tfifo] ) ,
         .data_o     ( {t_fifo_trig_dt[ind_tfifo], t_fifo_trig_time[ind_tfifo]} ) ,
         .async_empty_o ( t_fifo_trig_empty [ind_tfifo] ) , // SYNC with RD_CLK
         .async_full_o  ( c_fifo_trig_full  [ind_tfifo] ) ,  // SYNC with WR_CLK
         .async_afull_o ( c_fifo_trig_afull [ind_tfifo] )    // SYNC with WR_CLK
      );
      // Time Comparator
      always @(posedge t_clk_i) begin
         trig_t_gr_r[ind_tfifo]  <= $signed({1'b0,time_abs_r}) > $signed({1'b0,t_fifo_trig_time[ind_tfifo]});
         trig_t_eq_r[ind_tfifo]  <= (time_abs_m1_r == t_fifo_trig_time[ind_tfifo]);
      end
      // POP Generator
      always_comb begin : TRIG_DISPATCHER
         trig_pop[ind_tfifo] = 0;
         trig_pop_prev[ind_tfifo] = |({trig_pop_r[ind_tfifo], trig_pop_r2[ind_tfifo]});
         if (time_en_r & ~t_fifo_trig_empty_r[ind_tfifo] )
            if ( trig_t_gr_r[ind_tfifo] & ~trig_pop_prev[ind_tfifo] ) 
               trig_pop      [ind_tfifo] = 1'b1 ;
      end //ALWAYS
   end //FOR      
endgenerate      


///////////////////////////////////////////////////////////////////////////////
/// WAVE PORT
///////////////////////////////////////////////////////////////////////////////
genvar ind_wfifo;
generate
   for (ind_wfifo=0; ind_wfifo < OUT_WPORT_QTY; ind_wfifo=ind_wfifo+1) begin: WAVE_PORT
      // WaveForm FIFO
      BRAM_FIFO_DC_2 # (
         .FIFO_DW (168+48) , 
         .FIFO_AW (FIFO_DEPTH) ,
         .AFULL_MARGIN (GUARD)
      ) wave_fifo_inst ( 
         .wr_clk_i   ( c_clk_i   ) ,
         .wr_rst_ni  ( c_rst_ni  ) ,
         .wr_en_i    ( 1'b1   ) ,
         .push_i     ( c_fifo_wave_push_s   [ind_wfifo] ) ,
         .data_i     ( {c_fifo_data_in_r,c_fifo_time_in_r}     ) ,
         .flush_i    ( core_rst ),
         .rd_clk_i   ( t_clk_i   ) ,
         .rd_rst_ni  ( t_rst_ni  ) ,
         .rd_en_i    ( time_en_r ) ,
         .pop_i      ( wave_pop_r         [ind_wfifo] ) ,
         .data_o     ( {t_fifo_wave_dt[ind_wfifo],t_fifo_wave_time[ind_wfifo]} ) ,
         .async_empty_o ( t_fifo_wave_empty [ind_wfifo] ) , // SYNC with RD_CLK
         .async_full_o  ( c_fifo_wave_full  [ind_wfifo] ) ,  // SYNC with WR_CLK
         .async_afull_o ( c_fifo_wave_afull [ind_wfifo] )    // SYNC with WR_CLK
      );
      // Time Comparator
      always @(posedge t_clk_i) begin
         wave_t_gr_r[ind_wfifo]  <= $signed({1'b0,time_abs_r}) > $signed({1'b0,t_fifo_wave_time[ind_wfifo]});
         wave_t_eq_r[ind_wfifo]  <= (time_abs_m1_r == t_fifo_wave_time[ind_wfifo]);
      end
      // POP Generator
      always_comb begin : WAVE_DISPATCHER
         wave_pop[ind_wfifo]   = 0;
         wave_pop_prev[ind_wfifo] = |({wave_pop_r[ind_wfifo], wave_pop_r2[ind_wfifo]});
         if (time_en & ~t_fifo_wave_empty_r[ind_wfifo]) 
            if ( wave_t_gr_r[ind_wfifo] & ~wave_pop_prev[ind_wfifo] ) 
               wave_pop      [ind_wfifo] = m_axis_tready[ind_wfifo] ;
      end //ALWAYS
   end // FOR
endgenerate

///////////////////////////////////////////////////////////////////////////////
/// DATA PORT
///////////////////////////////////////////////////////////////////////////////
genvar ind_dfifo;
generate
   for (ind_dfifo=0; ind_dfifo < OUT_DPORT_QTY; ind_dfifo=ind_dfifo+1) begin: DATA_PORT
      // DATA FIFO
      BRAM_FIFO_DC_2 # (
         .FIFO_DW (OUT_DPORT_DW+48) , 
         .FIFO_AW (FIFO_DEPTH) ,
         .AFULL_MARGIN (GUARD)
      ) data_fifo_inst ( 
         .wr_clk_i   ( c_clk_i      ) ,
         .wr_rst_ni  ( c_rst_ni     ) ,
         .wr_en_i    ( 1'b1      ) ,
         .push_i     ( c_fifo_data_push_s[ind_dfifo] ) ,
         .data_i     ( {c_fifo_data_in_r[OUT_DPORT_DW-1:0],c_fifo_time_in_r}  ) ,
         .flush_i    ( core_rst     ),
         .rd_clk_i   ( t_clk_i      ) ,
         .rd_rst_ni  ( t_rst_ni     ) ,
         .rd_en_i    ( 1'b1         ) , // was time_en_r (see the trigger FIFO)
         .pop_i      ( data_pop_r        [ind_dfifo] ) ,
         .data_o     ( {t_fifo_data_dt[ind_dfifo], t_fifo_data_time[ind_dfifo]} ) ,
         .async_empty_o ( t_fifo_data_empty [ind_dfifo] ) , // SYNC with RD_CLK
         .async_full_o  ( c_fifo_data_full  [ind_dfifo] ) ,  // SYNC with WR_CLK
         .async_afull_o ( c_fifo_data_afull [ind_dfifo] )    // SYNC with WR_CLK
      );
      // Time Comparator
      always @(posedge t_clk_i) begin
         data_t_gr_r[ind_dfifo]  <= $signed({1'b0,time_abs_r}) > $signed({1'b0,t_fifo_data_time[ind_dfifo]});
         data_t_eq_r[ind_dfifo]  <= (time_abs_m1_r == t_fifo_data_time[ind_dfifo]);
      end
      // POP Generator
      always_comb begin : DATA_DISPATCHER
         data_pop[ind_dfifo] = 0;
         data_pop_prev[ind_dfifo] = |({data_pop_r[ind_dfifo], data_pop_r2[ind_dfifo]});
         if (time_en_r & ~t_fifo_data_empty_r[ind_dfifo] )
            if ( data_t_gr_r[ind_dfifo] & ~data_pop_prev[ind_dfifo] ) 
               data_pop      [ind_dfifo] = 1'b1 ;
      end //ALWAYS
   end //FOR      
endgenerate


///////////////////////////////////////////////////////////////////////////////
// LATE DISPATCH FLAGS (t_clk)
///////////////////////////////////////////////////////////////////////////////
// A pop is late when the equality comparator, registered from the same head
// entry and time as the existing greater-than comparator, is not set.
// Cleared by core reset / start (core_rst, brought into t_clk).
generate
   if (LATE_FLAG) begin : LATE
      wire [OUT_TRIG_QTY-1:0]  trig_late;
      wire [OUT_DPORT_QTY-1:0] data_late;
      wire [OUT_WPORT_QTY-1:0] wave_late;
      genvar il;
      for (il=0; il<OUT_TRIG_QTY;  il=il+1) begin : TL assign trig_late[il] = trig_pop[il] & ~trig_t_eq_r[il]; end
      for (il=0; il<OUT_DPORT_QTY; il=il+1) begin : DL assign data_late[il] = data_pop[il] & ~data_t_eq_r[il]; end
      for (il=0; il<OUT_WPORT_QTY; il=il+1) begin : WL assign wave_late[il] = wave_pop[il] & ~wave_t_eq_r[il]; end
      (* ASYNC_REG = "TRUE" *) reg core_rst_cdc, core_rst_t;
      reg [2:0] late_r;
      reg [7:0] first_r;
      reg [7:0] first_nxt;
      integer ip;
      always_comb begin
         first_nxt = 8'd0;
         for (ip=OUT_WPORT_QTY-1; ip>=0; ip=ip-1) if (wave_late[ip]) first_nxt = {1'b1, 2'd2, ip[4:0]};
         for (ip=OUT_DPORT_QTY-1; ip>=0; ip=ip-1) if (data_late[ip]) first_nxt = {1'b1, 2'd1, ip[4:0]};
         for (ip=OUT_TRIG_QTY-1;  ip>=0; ip=ip-1) if (trig_late[ip]) first_nxt = {1'b1, 2'd0, ip[4:0]};
      end
      always_ff @(posedge t_clk_i, negedge t_rst_ni)
         if (!t_rst_ni) begin
            core_rst_cdc <= 1'b0; core_rst_t <= 1'b0;
            late_r       <= 3'b000; first_r <= 8'd0;
         end else begin
            core_rst_cdc <= core_rst; core_rst_t <= core_rst_cdc;
            if (core_rst_t) begin
               late_r  <= 3'b000; first_r <= 8'd0;
            end else begin
               late_r  <= late_r | { |wave_late, |data_late, |trig_late };
               if (!first_r[7]) first_r <= first_nxt;
            end
         end
      assign t_late       = late_r;
      assign t_late_first = first_r;
   end else begin : NO_LATE
      assign t_late       = 3'b000;
      assign t_late_first = 8'd0;
   end
endgenerate

///////////////////////////////////////////////////////////////////////////////
// OUTPUTS
///////////////////////////////////////////////////////////////////////////////


///////////////////////////////////////////////////////////////////////////////
// OUT TRIGGERS
reg port_trig_r [OUT_TRIG_QTY];
integer ind_tport;
always_ff @ (posedge t_clk_i, negedge t_rst_ni) begin
   for (ind_tport=0; ind_tport < OUT_TRIG_QTY; ind_tport=ind_tport+1) begin: OUT_TRIG_PORT
      if (!t_rst_ni) 
         port_trig_r[ind_tport]   <= 1'b0;
      else if (time_rst_r) 
         port_trig_r[ind_tport]   <= 1'b0;
      else 
         if (trig_pop[ind_tport]) 
            port_trig_r[ind_tport] <= t_fifo_trig_dt[ind_tport] ;
   end
end
assign port_trig_o  = port_trig_r;

///////////////////////////////////////////////////////////////////////////////
// OUT DATA
reg [OUT_DPORT_DW-1:0]  port_dt_r [OUT_DPORT_QTY];
integer ind_dport;
always_ff @ (posedge t_clk_i, negedge t_rst_ni) begin
   for (ind_dport=0; ind_dport < OUT_DPORT_QTY; ind_dport=ind_dport+1) begin: OUT_DATA_PORT
      if (!t_rst_ni) 
         port_dt_r[ind_dport]   <= '{default:'0} ;
      else if (time_rst_r) 
         port_dt_r[ind_dport]   <= '{default:'0} ;
      else 
         if (data_pop[ind_dport]) 
            port_dt_r[ind_dport] <= t_fifo_data_dt[ind_dport] ;
   end
end
assign port_tvalid_o = data_pop_r;
assign port_tdata_o  = port_dt_r;


///////////////////////////////////////////////////////////////////////////////
// OUT WAVES
// REGISTERED OUTPUT
reg               m_axis_tvalid_r  [ OUT_WPORT_QTY] ;
reg [167:0]       m_axis_tdata_r   [ OUT_WPORT_QTY] ;
integer ind_wport;
always_ff @ (posedge t_clk_i, negedge t_rst_ni) begin
   for (ind_wport=0; ind_wport < OUT_WPORT_QTY; ind_wport=ind_wport+1) begin: OUT_WAVE_PORT
      if (!t_rst_ni) begin
         m_axis_tvalid_r[ind_wport]  <= 1'b0 ;
         m_axis_tdata_r [ind_wport]  <= '{default:'0} ;
      end else if (time_rst_r) begin 
         m_axis_tvalid_r[ind_wport]  <= 1'b0 ;
         m_axis_tdata_r [ind_wport]  <= '{default:'0} ;
      end else begin  
         if (wave_pop[ind_wport]) begin
            m_axis_tvalid_r[ind_wport] <= 1'b1;
         end
         else if (m_axis_tready[ind_wport]) begin
            m_axis_tvalid_r[ind_wport] <= 1'b0;
         end
         m_axis_tdata_r[ind_wport]  <= t_fifo_wave_dt [ind_wport] ;
      end
   end
end

assign m_axis_tvalid   = m_axis_tvalid_r ;
assign m_axis_tdata    = m_axis_tdata_r  ;

///// DEBUG
   assign fifo_dt_do           = {t_fifo_data_time[0][27:0], t_fifo_data_dt[0][3:0]} ;

   assign axi_fifo_do[31:28]   = t_fifo_data_dt[0][3:0] ;
   assign axi_fifo_do[27:12]   = t_fifo_data_time[0][15:0] ;
   assign axi_fifo_do[11: 8]   = { some_fifo_full , wfifo_full     , dfifo_full    , tfifo_full };
   assign axi_fifo_do[ 7: 4]   = { all_fifo_full , all_wfifo_full , all_dfifo_full, all_tfifo_full };
   assign axi_fifo_do[ 3: 0]   = { all_fifo_empty, all_wfifo_empty, all_dfifo_empty, all_tfifo_empty };

   assign c_fifo_do[15:11]   = { c_fifo_wave_push_s[0],c_fifo_data_push_s[1],c_fifo_data_push_s[0],c_fifo_trig_push_s[1],c_fifo_trig_push_s[0]};
   assign c_fifo_do[10: 9]   = { c_fifo_wave_full[1], c_fifo_wave_full[0] };
   assign c_fifo_do[ 8: 7]   = { c_fifo_data_full[1], c_fifo_data_full[0] };
   assign c_fifo_do[ 6: 5]   = { c_fifo_trig_full[1], c_fifo_trig_full[0] };
   assign c_fifo_do[ 4: 0]   = { all_fifo_full, all_wfifo_full, all_dfifo_full, all_tfifo_full, 1'b0 };

   assign t_fifo_do[15:11]   = { wave_pop_r[0], data_pop_r[1], data_pop_r[0], trig_pop_r[1], trig_pop_r[0]  } ;
   assign t_fifo_do[10: 9]   = { c_fifo_wave_empty[1], c_fifo_wave_empty[0] };
   assign t_fifo_do[ 8: 7]   = { c_fifo_data_empty[1], c_fifo_data_empty[0] };
   assign t_fifo_do[ 6: 5]   = { c_fifo_trig_empty[1], c_fifo_trig_empty[0] };
   assign t_fifo_do[ 4: 0]   = { all_fifo_empty, all_wfifo_empty, all_dfifo_empty, all_tfifo_empty, 1'b0 };
endmodule
   
